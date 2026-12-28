from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from superfusion.constants import FOUR_H_MS, PAPER_ONLY
from superfusion.data.cache import ParquetCache
from superfusion.data.fixtures import write_fixtures
from superfusion.data.market import load_market_data
from superfusion.data.venues import DVOL_STATUS_CACHED, latest_closed_4h_open_ms
from superfusion.live.bars import assert_last_bar_matches_latest_closed, latest_closed_4h_bar_utc
from superfusion.universe import V7_ACTIVE_UNIVERSE


def test_load_market_data_dvol_failure_preserves_fresh_ohlcv_and_funding(tmp_path: Path, monkeypatch, capsys):
    symbols = V7_ACTIVE_UNIVERSE
    write_fixtures(tmp_path, symbols=symbols, n_bars=300)
    cache = ParquetCache(tmp_path)
    before_klines = cache.load("klines_4h")
    before_funding = cache.load("funding")
    before_dvol = cache.load("dvol")
    assert before_klines is not None and before_funding is not None and before_dvol is not None
    new_open = int(before_klines["open_time"].max())
    stale_klines = before_klines[before_klines["open_time"] < new_open].copy()
    stale_funding = before_funding[before_funding["funding_time"] < new_open].copy()
    cache.save("klines_4h", stale_klines)
    cache.save("funding", stale_funding)
    cached_dvol_last = float(before_dvol["btc_dvol_close"].iloc[-1])
    cached_dvol_times = set(before_dvol["open_time"].tolist())

    def fake_probe(self, symbol, lookback_bars):
        return pd.DataFrame()

    def fake_fetch_symbol(self, symbol, lookback_bars=1400, *, kline_bars=None, premium_bars=None, oi_bars=None):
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
        funding = pd.DataFrame([{"funding_time": new_open, "symbol": symbol, "funding_rate": 0.0003}])
        oi = pd.DataFrame([{"open_time": new_open, "symbol": symbol, "sum_open_interest": 1.0}])
        return {"klines": klines, "premium": premium, "funding": funding, "oi": oi}

    def fake_dvol(self, start_ms=None):
        raise RuntimeError("Deribit DVOL fetch failed")

    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient._binance_klines", fake_probe)
    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient.fetch_symbol", fake_fetch_symbol)
    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient.fetch_dvol", fake_dvol)

    mkt = load_market_data(tmp_path, symbols=list(symbols), fixture_mode=False, refresh=True)
    after_klines = cache.load("klines_4h")
    after_funding = cache.load("funding")
    after_dvol = cache.load("dvol")
    assert after_klines is not None and after_funding is not None and after_dvol is not None
    assert int(mkt.times[-1]) == new_open
    assert new_open in set(after_klines["open_time"].tolist())
    assert set(symbols).issubset(set(after_klines.loc[after_klines["open_time"] == new_open, "symbol"]))
    assert new_open in set(after_funding["funding_time"].tolist())
    assert set(after_dvol["open_time"].tolist()) == cached_dvol_times
    assert float(after_dvol["btc_dvol_close"].iloc[-1]) == cached_dvol_last
    assert mkt.dvol_status == DVOL_STATUS_CACHED
    assert float(mkt.dvol_vals[-1]) == cached_dvol_last
    captured = capsys.readouterr().out
    assert "Deribit DVOL unavailable" in captured
    assert "carrying forward last cached DVOL" in captured
    assert PAPER_ONLY is True


def test_stale_last_bar_utc_fails_loudly_when_closed_4h_bar_is_missed():
    now = datetime(2026, 12, 28, 12, 1, tzinfo=UTC)
    assert latest_closed_4h_bar_utc(now) == "2026-12-28T12:00:00Z"
    with pytest.raises(RuntimeError, match="stale or skipped"):
        assert_last_bar_matches_latest_closed("2026-12-28T08:00:00Z", now=now)


def test_last_bar_utc_passes_when_it_matches_latest_closed_4h_bar():
    now = datetime(2026, 12, 28, 12, 1, tzinfo=UTC)
    assert assert_last_bar_matches_latest_closed("2026-12-28T12:00:00Z", now=now) == "2026-12-28T12:00:00Z"


def test_same_bar_rerun_is_valid_when_last_bar_already_matches_latest_close():
    now = datetime(2026, 12, 28, 12, 5, tzinfo=UTC)
    expected = latest_closed_4h_bar_utc(now)
    assert expected == "2026-12-28T12:00:00Z"
    assert assert_last_bar_matches_latest_closed(expected, now=now) == expected


def test_latest_closed_4h_open_matches_bar_clock():
    now = datetime(2026, 12, 28, 12, 1, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    assert latest_closed_4h_open_ms(now_ms) == now_ms - (now_ms % FOUR_H_MS) - FOUR_H_MS
