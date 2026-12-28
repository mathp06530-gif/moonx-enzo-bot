from pathlib import Path

import pandas as pd

from superfusion.constants import FOUR_H_MS, PAPER_ONLY
from superfusion.data.cache import ParquetCache
from superfusion.data.fixtures import write_fixtures
from superfusion.data.market import load_market_data
from superfusion.data.venues import (
    FULL_LOOKBACK_BARS,
    incremental_lookback_bars,
    refresh_universe_resilient,
)
from superfusion.universe import UNIVERSE_40


def test_parquet_cache_upsert_appends_new_bars(tmp_path: Path):
    cache = ParquetCache(tmp_path)
    first = pd.DataFrame(
        {
            "symbol": ["BTCUSDT", "BTCUSDT"],
            "open_time": [1, 2],
            "close": [10.0, 11.0],
        }
    )
    second = pd.DataFrame(
        {
            "symbol": ["BTCUSDT", "BTCUSDT"],
            "open_time": [2, 3],
            "close": [11.5, 12.0],
        }
    )
    cache.upsert("klines_4h", first, ["symbol", "open_time"])
    merged = cache.upsert("klines_4h", second, ["symbol", "open_time"])
    assert list(merged["open_time"]) == [1, 2, 3]
    assert float(merged.loc[merged["open_time"] == 2, "close"].iloc[0]) == 11.5
    reloaded = cache.load("klines_4h")
    assert reloaded is not None
    assert list(reloaded["open_time"]) == [1, 2, 3]


def test_incremental_lookback_uses_full_history_without_cache():
    assert incremental_lookback_bars(None, symbol="BTCUSDT", time_col="open_time") == FULL_LOOKBACK_BARS
    short = pd.DataFrame({"symbol": ["BTCUSDT"] * 10, "open_time": list(range(10))})
    assert incremental_lookback_bars(short, symbol="BTCUSDT", time_col="open_time") == FULL_LOOKBACK_BARS


def test_incremental_lookback_is_short_when_cache_is_warm():
    cutoff_open = pd.Timestamp.now(tz="UTC").floor("4h")
    last_closed = int(cutoff_open.value // 10**6) - FOUR_H_MS
    times = [last_closed - i * FOUR_H_MS for i in range(300)][::-1]
    cached = pd.DataFrame({"symbol": ["BTCUSDT"] * len(times), "open_time": times})
    lookback = incremental_lookback_bars(cached, symbol="BTCUSDT", time_col="open_time")
    assert lookback < FULL_LOOKBACK_BARS
    assert lookback <= 16


def test_refresh_appends_only_new_bars_when_cache_exists(tmp_path: Path, monkeypatch):
    symbols = UNIVERSE_40[:2]
    write_fixtures(tmp_path, symbols=symbols, n_bars=300)
    cache = ParquetCache(tmp_path)
    before = cache.load("klines_4h")
    assert before is not None
    before_times = set(before["open_time"].tolist())
    last_open = int(before["open_time"].max())
    new_open = last_open + FOUR_H_MS
    calls: list[tuple[str, int | None, int | None, int | None]] = []

    def fake_probe(self, symbol, lookback_bars):
        return pd.DataFrame()

    def fake_fetch_symbol(self, symbol, lookback_bars=1400, *, kline_bars=None, premium_bars=None, oi_bars=None):
        calls.append((symbol, kline_bars, premium_bars, oi_bars))
        klines = pd.DataFrame(
            [
                {
                    "open_time": new_open,
                    "symbol": symbol,
                    "open": 1.0,
                    "high": 1.1,
                    "low": 0.9,
                    "close": 1.05,
                    "volume": 10.0,
                    "close_time": new_open + FOUR_H_MS - 1,
                    "quote_volume": 12_000_000.0,
                }
            ]
        )
        premium = pd.DataFrame([{"open_time": new_open, "symbol": symbol, "close": 0.0001}])
        funding = pd.DataFrame([{"funding_time": new_open, "symbol": symbol, "funding_rate": 0.0001}])
        oi = pd.DataFrame([{"open_time": new_open, "symbol": symbol, "sum_open_interest": 1.0}])
        return {"klines": klines, "premium": premium, "funding": funding, "oi": oi}

    def fake_dvol(self, start_ms=None):
        return pd.DataFrame([{"open_time": new_open, "btc_dvol_close": 50.0}])

    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient._binance_klines", fake_probe)
    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient.fetch_symbol", fake_fetch_symbol)
    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient.fetch_dvol", fake_dvol)

    merged = refresh_universe_resilient(symbols, cache=cache)
    assert calls
    for _symbol, kline_bars, premium_bars, oi_bars in calls:
        assert kline_bars is not None and kline_bars < FULL_LOOKBACK_BARS
        assert premium_bars is not None and premium_bars < FULL_LOOKBACK_BARS
        assert oi_bars is not None and oi_bars < FULL_LOOKBACK_BARS
    after = cache.load("klines_4h")
    assert after is not None
    after_times = set(after["open_time"].tolist())
    assert before_times.issubset(after_times)
    assert new_open in after_times
    assert len(after) > len(before)
    assert set(merged["klines_4h"]["open_time"]) == after_times


def test_load_market_data_keeps_cached_history_on_refresh(tmp_path: Path, monkeypatch):
    symbols = UNIVERSE_40[:2]
    write_fixtures(tmp_path, symbols=symbols, n_bars=300)
    cache = ParquetCache(tmp_path)
    before = cache.load("klines_4h")
    assert before is not None
    n_before = len(before)

    def fake_refresh(symbols_arg, lookback_bars=FULL_LOOKBACK_BARS, cache=None, timeout_s=20.0, max_retries=4):
        assert cache is not None
        last_open = int(cache.load("klines_4h")["open_time"].max())
        new_open = last_open + FOUR_H_MS
        rows = []
        for symbol in symbols_arg:
            rows.append(
                {
                    "open_time": new_open,
                    "symbol": symbol,
                    "open": 1.0,
                    "high": 1.1,
                    "low": 0.9,
                    "close": 1.05,
                    "volume": 10.0,
                    "close_time": new_open + FOUR_H_MS - 1,
                    "quote_volume": 12_000_000.0,
                }
            )
        cache.upsert("klines_4h", pd.DataFrame(rows), ["symbol", "open_time"])
        return {"klines_4h": cache.load("klines_4h")}

    monkeypatch.setattr("superfusion.data.market.refresh_universe_resilient", fake_refresh)
    mkt = load_market_data(tmp_path, symbols=list(symbols), fixture_mode=False, refresh=True)
    after = cache.load("klines_4h")
    assert after is not None
    assert len(after) == n_before + len(symbols)
    assert mkt.n_t >= 300
    assert PAPER_ONLY is True


def test_paper_live_workflow_rolls_data_cache_without_committing_it():
    workflow = Path(".github/workflows/paper-live-4h.yml").read_text(encoding="utf-8")
    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "actions/cache@v4" in workflow
    assert "path: data/cache" in workflow
    assert "paper-live-data-cache-${{ github.run_id }}" in workflow
    assert "paper-live-data-cache-" in workflow
    assert "data/cache/" in gitignore
    assert "Publish paper-live-state only" in workflow
    assert "assert_last_bar_matches_latest_closed" in workflow
    assert "last_bar_utc" in workflow
    assert PAPER_ONLY is True
