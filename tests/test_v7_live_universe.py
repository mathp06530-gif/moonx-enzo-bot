from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import pytest

from superfusion.constants import FOUR_H_MS, PAPER_ONLY
from superfusion.data.venues import (
    GATE,
    KUCOIN,
    OKX,
    ResilientPublicClient,
    refresh_universe_resilient,
)
from superfusion.universe import (
    UNIVERSE_40,
    V7_ACTIVE_UNIVERSE,
    V7_DELISTED_SYMBOLS,
    assert_v7_universe,
)


class _FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _RecordingSession:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        self.calls.append((url, params))
        return self.handler(url, params or {})


def _closed_open_ms() -> int:
    now = pd.Timestamp.now(tz="UTC")
    floored = now.floor("4h")
    return int(floored.value // 10**6) - FOUR_H_MS


def test_v7_delisted_and_active_universe_keep_backtest_parity():
    assert V7_DELISTED_SYMBOLS == frozenset({"FTMUSDT", "MKRUSDT"})
    assert "1000PEPEUSDT" in V7_ACTIVE_UNIVERSE
    assert "SUSDT" not in V7_ACTIVE_UNIVERSE
    assert "SKYUSDT" not in V7_ACTIVE_UNIVERSE
    assert len(V7_ACTIVE_UNIVERSE) == 38
    assert tuple(s for s in UNIVERSE_40 if s not in V7_DELISTED_SYMBOLS) == V7_ACTIVE_UNIVERSE
    assert PAPER_ONLY is True


def test_assert_v7_universe_passes_with_exact_38_active_pairs():
    assert_v7_universe(V7_ACTIVE_UNIVERSE)
    assert_v7_universe(list(V7_ACTIVE_UNIVERSE))


def test_assert_v7_universe_allows_delisted_symbols_to_be_absent_or_present():
    assert_v7_universe(V7_ACTIVE_UNIVERSE)
    assert_v7_universe(list(V7_ACTIVE_UNIVERSE) + ["FTMUSDT", "MKRUSDT"])


def test_assert_v7_universe_fails_loudly_if_1000pepe_missing():
    loaded = [s for s in V7_ACTIVE_UNIVERSE if s != "1000PEPEUSDT"]
    with pytest.raises(RuntimeError, match="1000PEPEUSDT"):
        assert_v7_universe(loaded)


def test_assert_v7_universe_fails_loudly_if_any_other_active_pair_missing():
    loaded = [s for s in V7_ACTIVE_UNIVERSE if s != "BTCUSDT"]
    with pytest.raises(RuntimeError, match="BTCUSDT"):
        assert_v7_universe(loaded)


def test_assert_v7_universe_fails_on_unexpected_extra_symbol():
    loaded = list(V7_ACTIVE_UNIVERSE) + ["SUSDT"]
    with pytest.raises(RuntimeError, match="SUSDT"):
        assert_v7_universe(loaded)


def _pepe_handler_factory(open_ms: int):
    raw_ohlc = {
        "open": 0.0000038022,
        "high": 0.0000038238,
        "low": 0.0000037873,
        "close": 0.0000038097,
        "volume": 81303.0,
        "quote_volume": 3093721.968,
    }

    def handler(url: str, params: dict[str, Any]):
        if url.startswith(f"{GATE}/api/v4/futures/usdt/candlesticks"):
            assert params["contract"] == "PEPE_USDT"
            return _FakeResponse(
                [
                    {
                        "t": open_ms // 1000,
                        "o": str(raw_ohlc["open"]),
                        "h": str(raw_ohlc["high"]),
                        "l": str(raw_ohlc["low"]),
                        "c": str(raw_ohlc["close"]),
                        "v": raw_ohlc["volume"],
                        "sum": str(raw_ohlc["quote_volume"]),
                    }
                ]
            )
        if url.startswith(f"{OKX}/api/v5/market/history-candles"):
            assert params["instId"] == "PEPE-USDT-SWAP"
            return _FakeResponse(
                {
                    "code": "0",
                    "data": [
                        [
                            str(open_ms),
                            str(raw_ohlc["open"]),
                            str(raw_ohlc["high"]),
                            str(raw_ohlc["low"]),
                            str(raw_ohlc["close"]),
                            str(raw_ohlc["volume"]),
                            "813030000000",
                            str(raw_ohlc["quote_volume"]),
                            "1",
                        ]
                    ],
                }
            )
        if url.startswith(f"{KUCOIN}/api/v1/kline/query"):
            assert params["symbol"] == "PEPEUSDTM"
            return _FakeResponse(
                {
                    "code": "200000",
                    "data": [
                        [
                            open_ms,
                            raw_ohlc["open"],
                            raw_ohlc["high"],
                            raw_ohlc["low"],
                            raw_ohlc["close"],
                            raw_ohlc["volume"],
                            raw_ohlc["quote_volume"],
                        ]
                    ],
                }
            )
        if "binance.com" in url:
            return _FakeResponse([], status_code=451)
        return _FakeResponse({}, status_code=404)

    return handler, raw_ohlc


@pytest.mark.parametrize(
    "fetcher_name",
    ["_gate_klines", "_okx_klines", "_kucoin_klines"],
)
def test_1000pepe_alias_and_scale_on_fallback_venues(fetcher_name: str):
    open_ms = _closed_open_ms()
    handler, raw = _pepe_handler_factory(open_ms)
    session = _RecordingSession(handler)
    client = ResilientPublicClient(session=session, max_retries=1)
    client.binance_blocked = True
    df = getattr(client, fetcher_name)("1000PEPEUSDT", 8)
    assert not df.empty
    row = df.iloc[-1]
    assert row["symbol"] == "1000PEPEUSDT"
    assert float(row["open"]) == pytest.approx(raw["open"] * 1000.0)
    assert float(row["high"]) == pytest.approx(raw["high"] * 1000.0)
    assert float(row["low"]) == pytest.approx(raw["low"] * 1000.0)
    assert float(row["close"]) == pytest.approx(raw["close"] * 1000.0)
    assert float(row["volume"]) == pytest.approx(raw["volume"] / 1000.0)
    assert float(row["quote_volume"]) == pytest.approx(raw["quote_volume"])
    joined = " ".join(url + str(params) for url, params in session.calls)
    assert "1000PEPE" not in joined
    assert "PEPE" in joined


def test_binance_1000pepe_klines_are_not_rescaled():
    open_ms = _closed_open_ms()

    def handler(url: str, params: dict[str, Any]):
        assert params["symbol"] == "1000PEPEUSDT"
        return _FakeResponse(
            [
                [
                    open_ms,
                    "0.0038022",
                    "0.0038238",
                    "0.0037873",
                    "0.0038097",
                    "3566563096",
                    open_ms + FOUR_H_MS - 1,
                    "13566579.0914170",
                    1,
                    "0",
                    "0",
                    "0",
                ]
            ]
        )

    client = ResilientPublicClient(session=_RecordingSession(handler), max_retries=1)
    df = client._binance_klines("1000PEPEUSDT", 8)
    row = df.iloc[-1]
    assert float(row["close"]) == pytest.approx(0.0038097)
    assert float(row["volume"]) == pytest.approx(3566563096.0)
    assert float(row["quote_volume"]) == pytest.approx(13566579.0914170)


def test_kline_fetch_logs_per_exchange_failures(caplog: pytest.LogCaptureFixture):
    def handler(url: str, params: dict[str, Any]):
        if url.startswith(GATE):
            return _FakeResponse({"label": "CONTRACT_NOT_FOUND"}, status_code=400)
        if url.startswith(OKX):
            return _FakeResponse({"code": "51001", "data": [], "msg": "Instrument ID doesn't exist."})
        if url.startswith(KUCOIN):
            return _FakeResponse({"code": "200000", "data": []})
        return _FakeResponse([], status_code=451)

    client = ResilientPublicClient(session=_RecordingSession(handler), max_retries=1)
    client.binance_blocked = True
    with caplog.at_level(logging.WARNING):
        df = client._klines("1000PEPEUSDT", 4)
    assert df.empty
    text = caplog.text
    assert "1000PEPEUSDT" in text
    assert "gate" in text.lower()
    assert "okx" in text.lower()
    assert "kucoin" in text.lower()


def test_refresh_skips_delisted_v7_symbols(monkeypatch: pytest.MonkeyPatch, tmp_path, capsys):
    fetched: list[str] = []

    def fake_probe(self, symbol, lookback_bars):
        return pd.DataFrame()

    def fake_fetch_symbol(self, symbol, lookback_bars=1400, *, kline_bars=None, premium_bars=None, oi_bars=None):
        fetched.append(symbol)
        open_ms = _closed_open_ms()
        klines = pd.DataFrame(
            [
                {
                    "open_time": open_ms,
                    "symbol": symbol,
                    "open": 1.0,
                    "high": 1.1,
                    "low": 0.9,
                    "close": 1.05,
                    "volume": 10.0,
                    "close_time": open_ms + FOUR_H_MS - 1,
                    "quote_volume": 12_000_000.0,
                }
            ]
        )
        return {
            "klines": klines,
            "premium": pd.DataFrame(columns=["open_time", "symbol", "close"]),
            "funding": pd.DataFrame(columns=["funding_time", "symbol", "funding_rate"]),
            "oi": pd.DataFrame(columns=["open_time", "symbol", "sum_open_interest"]),
        }

    def fake_dvol(self, start_ms=None):
        return pd.DataFrame([{"open_time": _closed_open_ms(), "btc_dvol_close": 50.0}])

    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient._binance_klines", fake_probe)
    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient.fetch_symbol", fake_fetch_symbol)
    monkeypatch.setattr("superfusion.data.venues.ResilientPublicClient.fetch_dvol", fake_dvol)

    refresh_universe_resilient(["BTCUSDT", "FTMUSDT", "MKRUSDT", "1000PEPEUSDT"])
    assert fetched == ["BTCUSDT", "1000PEPEUSDT"]
    out = capsys.readouterr().out
    assert "FTMUSDT" in out
    assert "MKRUSDT" in out
    assert PAPER_ONLY is True
