"""Geo-resilient public perpetual market data. No API keys, no order endpoints."""

from __future__ import annotations

import logging
import time
from typing import Any

import pandas as pd
import requests

from superfusion.constants import FOUR_H_MS, PAPER_TRADING_LABEL
from superfusion.data.cache import ParquetCache
from superfusion.safety import assert_paper_only
from superfusion.universe import V7_DELISTED_SYMBOLS

LOGGER = logging.getLogger(__name__)

FULL_LOOKBACK_BARS = 1400
MIN_CACHED_BARS_FOR_INCREMENTAL = 240
INCREMENTAL_OVERLAP_BARS = 4
INCREMENTAL_MIN_BARS = 8
DVOL_HOUR_MS = 60 * 60 * 1000
DVOL_FETCH_ATTEMPTS = 3
DVOL_STATUS_FRESH = "fresh"
DVOL_STATUS_CACHED = "cached_carry_forward"
PRIMARY_FRAME_NAMES = ("klines_4h", "premium_4h", "funding", "metrics_4h")
FRAME_UPSERT_KEYS: dict[str, list[str]] = {
    "klines_4h": ["symbol", "open_time"],
    "premium_4h": ["symbol", "open_time"],
    "funding": ["symbol", "funding_time"],
    "metrics_4h": ["symbol", "open_time"],
    "dvol": ["open_time"],
}

OKX = "https://www.okx.com"
GATE = "https://api.gateio.ws"
KUCOIN = "https://api-futures.kucoin.com"
BINANCE_FAPI = "https://fapi.binance.com"
DERIBIT = "https://www.deribit.com/api/v2"

# Binance USD-M 1000PEPEUSDT is quoted per 1000 PEPE. Gate/OKX/KuCoin list 1-PEPE contracts.
VENUE_SYMBOL_ALIASES: dict[str, dict[str, str]] = {
    "1000PEPEUSDT": {
        "gate": "PEPE_USDT",
        "okx_swap": "PEPE-USDT-SWAP",
        "okx_index": "PEPE-USDT",
        "kucoin": "PEPEUSDTM",
    }
}
FALLBACK_KLINE_SCALE: dict[str, dict[str, float]] = {
    "1000PEPEUSDT": {"price": 1000.0, "volume": 0.001},
}


def _now_ms() -> int:
    return int(time.time() * 1000)


def latest_closed_4h_close_ms(now_ms: int | None = None) -> int:
    now = _now_ms() if now_ms is None else int(now_ms)
    return now - (now % FOUR_H_MS)


def latest_closed_4h_open_ms(now_ms: int | None = None) -> int:
    return latest_closed_4h_close_ms(now_ms) - FOUR_H_MS


def _closed_cutoff_ms() -> int:
    return latest_closed_4h_close_ms()


def _cached_symbol_frame(cached: pd.DataFrame | None, symbol: str | None) -> pd.DataFrame:
    if cached is None or cached.empty:
        return pd.DataFrame()
    if symbol is None or "symbol" not in cached.columns:
        return cached
    return cached[cached["symbol"] == symbol]


def incremental_lookback_bars(
    cached: pd.DataFrame | None,
    *,
    symbol: str | None,
    time_col: str,
    full_lookback: int = FULL_LOOKBACK_BARS,
    bar_ms: int = FOUR_H_MS,
    min_cached_bars: int = MIN_CACHED_BARS_FOR_INCREMENTAL,
) -> int:
    """Return a short lookback when cache already holds enough history."""
    sub = _cached_symbol_frame(cached, symbol)
    if sub.empty or time_col not in sub.columns or len(sub) < min_cached_bars:
        return full_lookback
    last = pd.to_numeric(sub[time_col], errors="coerce").max()
    if pd.isna(last) or int(last) <= 0:
        return full_lookback
    cutoff = _closed_cutoff_ms()
    gap_bars = max(0, int((cutoff - int(last) + bar_ms - 1) // bar_ms))
    needed = gap_bars + INCREMENTAL_OVERLAP_BARS
    return int(min(full_lookback, max(INCREMENTAL_MIN_BARS, needed)))


def _warn_fetch_failure(kind: str, symbol: str, exchange: str, error: object) -> None:
    LOGGER.warning(
        "PAPER TRADING %s fetch failed symbol=%s exchange=%s error=%s",
        kind,
        symbol,
        exchange,
        error,
    )


def _gate_contract(symbol: str) -> str:
    alias = VENUE_SYMBOL_ALIASES.get(symbol, {}).get("gate")
    return alias if alias else symbol.replace("USDT", "_USDT")


def _kucoin_symbol(symbol: str) -> str:
    alias = VENUE_SYMBOL_ALIASES.get(symbol, {}).get("kucoin")
    if alias:
        return alias
    return "XBTUSDTM" if symbol == "BTCUSDT" else f"{symbol}M"


def _scale_fallback_klines(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    spec = FALLBACK_KLINE_SCALE.get(symbol)
    if spec is None or df is None or df.empty:
        return df
    out = df.copy()
    price = float(spec["price"])
    volume = float(spec["volume"])
    for col in ("open", "high", "low", "close"):
        out[col] = out[col].astype(float) * price
    out["volume"] = out["volume"].astype(float) * volume
    return out


def dvol_incremental_start_ms(cached: pd.DataFrame | None) -> int | None:
    if cached is None or cached.empty or "open_time" not in cached.columns:
        return None
    last = pd.to_numeric(cached["open_time"], errors="coerce").max()
    if pd.isna(last) or int(last) <= 0:
        return None
    return int(last) - 2 * DVOL_HOUR_MS


class ResilientPublicClient:
    """Fetch public 4H perpetual data with venue fallbacks for geo-blocked runners."""

    def __init__(self, timeout_s: float = 20.0, max_retries: int = 4, session: requests.Session | None = None) -> None:
        assert_paper_only()
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": f"superfusion-{PAPER_TRADING_LABEL}"})
        self.last_status: dict[str, int] = {}
        self.binance_blocked = False

    def _get(self, url: str, params: dict[str, Any] | None = None) -> tuple[int, Any]:
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout_s)
                self.last_status[url] = resp.status_code
                if resp.status_code in {418, 429, 500, 502, 503, 504}:
                    raise requests.HTTPError(f"retryable {resp.status_code}", response=resp)
                if resp.status_code in {403, 451}:
                    if "binance.com" in url:
                        self.binance_blocked = True
                    return resp.status_code, None
                resp.raise_for_status()
                return resp.status_code, resp.json()
            except (requests.RequestException, ValueError) as exc:
                last_err = exc
                time.sleep(min(6.0, 0.35 * (2**attempt)))
        raise RuntimeError(f"Public GET failed: {url}") from last_err

    def fetch_symbol(
        self,
        symbol: str,
        lookback_bars: int = 1400,
        *,
        kline_bars: int | None = None,
        premium_bars: int | None = None,
        oi_bars: int | None = None,
    ) -> dict[str, pd.DataFrame]:
        klines = self._klines(symbol, kline_bars if kline_bars is not None else lookback_bars)
        if klines.empty:
            raise RuntimeError(f"No public 4H klines for {symbol}")
        return {
            "klines": klines,
            "premium": self._premium(symbol, premium_bars if premium_bars is not None else lookback_bars),
            "funding": self._funding(symbol),
            "oi": self._open_interest(symbol, oi_bars if oi_bars is not None else lookback_bars),
        }

    def fetch_dvol(self, start_ms: int | None = None) -> pd.DataFrame:
        last_err: Exception | None = None
        for attempt in range(DVOL_FETCH_ATTEMPTS):
            try:
                return self._fetch_dvol_once(start_ms=start_ms)
            except Exception as exc:
                last_err = exc
                LOGGER.warning(
                    "PAPER TRADING Deribit DVOL attempt %s/%s failed timeout_s=%s error=%s",
                    attempt + 1,
                    DVOL_FETCH_ATTEMPTS,
                    self.timeout_s,
                    exc,
                )
                if attempt + 1 < DVOL_FETCH_ATTEMPTS:
                    time.sleep(min(6.0, 0.4 * (2**attempt)))
        raise RuntimeError("Deribit DVOL fetch failed after retries") from last_err

    def _fetch_dvol_once(self, start_ms: int | None = None) -> pd.DataFrame:
        end_ms = _now_ms()
        default_start = end_ms - 400 * 24 * 60 * 60 * 1000
        start_ms = default_start if start_ms is None else max(int(start_ms), default_start)
        status, raw = self._get(
            f"{DERIBIT}/public/get_volatility_index_data",
            {
                "currency": "BTC",
                "start_timestamp": start_ms,
                "end_timestamp": end_ms,
                "resolution": "3600",
            },
        )
        if status != 200 or not raw:
            raise RuntimeError(f"Deribit DVOL fetch failed status={status}")
        data = raw.get("result", {}).get("data", []) if isinstance(raw, dict) else []
        rows = [
            {"open_time": int(item[0]), "btc_dvol_close": float(item[4])}
            for item in data
        ]
        frame = pd.DataFrame(rows)
        if frame.empty:
            raise RuntimeError("Deribit DVOL fetch returned no rows")
        return frame

    def _first_nonempty(
        self,
        kind: str,
        symbol: str,
        named_fetchers: list[tuple[str, Any]],
    ) -> pd.DataFrame:
        for exchange, fetcher in named_fetchers:
            try:
                df = fetcher()
            except Exception as exc:
                _warn_fetch_failure(kind, symbol, exchange, exc)
                continue
            if df is not None and not df.empty:
                return df
            _warn_fetch_failure(kind, symbol, exchange, "empty response")
        return pd.DataFrame()

    def _klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        fetchers: list[tuple[str, Any]] = [
            ("gate", lambda: self._gate_klines(symbol, lookback_bars)),
            ("okx", lambda: self._okx_klines(symbol, lookback_bars)),
            ("kucoin", lambda: self._kucoin_klines(symbol, lookback_bars)),
        ]
        if not self.binance_blocked:
            fetchers.append(("binance", lambda: self._binance_klines(symbol, lookback_bars)))
        return self._first_nonempty("klines", symbol, fetchers)

    def _premium(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        fetchers: list[tuple[str, Any]] = [
            ("gate", lambda: self._gate_premium(symbol, lookback_bars)),
            ("okx", lambda: self._okx_premium(symbol, lookback_bars)),
        ]
        if not self.binance_blocked:
            fetchers.append(("binance", lambda: self._binance_premium(symbol, lookback_bars)))
        df = self._first_nonempty("premium", symbol, fetchers)
        if df.empty:
            return pd.DataFrame(columns=["open_time", "symbol", "close"])
        return df

    def _funding(self, symbol: str) -> pd.DataFrame:
        fetchers: list[tuple[str, Any]] = [
            ("gate", lambda: self._gate_funding(symbol)),
            ("okx", lambda: self._okx_funding(symbol)),
            ("kucoin", lambda: self._kucoin_funding(symbol)),
        ]
        if not self.binance_blocked:
            fetchers.append(("binance", lambda: self._binance_funding(symbol)))
        df = self._first_nonempty("funding", symbol, fetchers)
        if df.empty:
            return pd.DataFrame(columns=["funding_time", "symbol", "funding_rate"])
        return df

    def _open_interest(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        fetchers: list[tuple[str, Any]] = [
            ("gate", lambda: self._gate_oi(symbol, lookback_bars)),
            ("okx", lambda: self._okx_oi(symbol, lookback_bars)),
        ]
        if not self.binance_blocked:
            fetchers.append(("binance", lambda: self._binance_oi(symbol, lookback_bars)))
        df = self._first_nonempty("open_interest", symbol, fetchers)
        if df.empty:
            return pd.DataFrame(columns=["open_time", "symbol", "sum_open_interest"])
        return df

    def _binance_klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        status, raw = self._get(
            f"{BINANCE_FAPI}/fapi/v1/klines",
            {"symbol": symbol, "interval": "4h", "limit": min(1500, lookback_bars)},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = []
        for item in raw:
            open_time = int(item[0])
            if open_time >= cutoff:
                continue
            rows.append(
                {
                    "open_time": open_time,
                    "symbol": symbol,
                    "open": float(item[1]),
                    "high": float(item[2]),
                    "low": float(item[3]),
                    "close": float(item[4]),
                    "volume": float(item[5]),
                    "close_time": int(item[6]),
                    "quote_volume": float(item[7]),
                    "taker_buy_quote_volume": float(item[10]) if len(item) > 10 else float("nan"),
                }
            )
        return pd.DataFrame(rows)

    def _gate_klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        contract = _gate_contract(symbol)
        status, raw = self._get(
            f"{GATE}/api/v4/futures/usdt/candlesticks",
            {"contract": contract, "interval": "4h", "limit": min(2000, lookback_bars)},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = []
        for item in raw:
            open_time = int(item["t"]) * 1000
            if open_time >= cutoff:
                continue
            close = float(item["c"])
            rows.append(
                {
                    "open_time": open_time,
                    "symbol": symbol,
                    "open": float(item["o"]),
                    "high": float(item["h"]),
                    "low": float(item["l"]),
                    "close": close,
                    "volume": float(item.get("v", 0.0)),
                    "close_time": open_time + FOUR_H_MS - 1,
                    "quote_volume": float(item.get("sum", 0.0)),
                }
            )
        return _scale_fallback_klines(pd.DataFrame(rows), symbol)

    def _okx_klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        inst = _okx_swap(symbol)
        rows: list[dict[str, Any]] = []
        after = None
        cutoff = _closed_cutoff_ms()
        while len(rows) < lookback_bars:
            params: dict[str, Any] = {"instId": inst, "bar": "4H", "limit": "100"}
            if after is not None:
                params["after"] = str(after)
            status, raw = self._get(f"{OKX}/api/v5/market/history-candles", params)
            if status != 200 or not raw or raw.get("code") != "0" or not raw.get("data"):
                break
            batch = raw["data"]
            for item in batch:
                open_time = int(item[0])
                if open_time >= cutoff or str(item[8]) == "0":
                    continue
                rows.append(
                    {
                        "open_time": open_time,
                        "symbol": symbol,
                        "open": float(item[1]),
                        "high": float(item[2]),
                        "low": float(item[3]),
                        "close": float(item[4]),
                        "volume": float(item[5]),
                        "close_time": open_time + FOUR_H_MS - 1,
                        "quote_volume": float(item[7]),
                    }
                )
            after = int(batch[-1][0])
            if len(batch) < 100:
                break
        if not rows:
            return pd.DataFrame()
        return _scale_fallback_klines(
            pd.DataFrame(rows).drop_duplicates("open_time").sort_values("open_time"),
            symbol,
        )

    def _kucoin_klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        ksym = _kucoin_symbol(symbol)
        end = _now_ms()
        start = end - lookback_bars * FOUR_H_MS
        status, raw = self._get(
            f"{KUCOIN}/api/v1/kline/query",
            {"symbol": ksym, "granularity": 240, "from": start, "to": end},
        )
        if status != 200 or not raw or not raw.get("data"):
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = []
        for item in raw["data"]:
            open_time = int(item[0])
            if open_time >= cutoff:
                continue
            close = float(item[4])
            vol = float(item[5])
            rows.append(
                {
                    "open_time": open_time,
                    "symbol": symbol,
                    "open": float(item[1]),
                    "high": float(item[2]),
                    "low": float(item[3]),
                    "close": close,
                    "volume": vol,
                    "close_time": open_time + FOUR_H_MS - 1,
                    "quote_volume": float(item[6]) if len(item) > 6 else vol * close,
                }
            )
        return _scale_fallback_klines(pd.DataFrame(rows), symbol)

    def _binance_premium(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        status, raw = self._get(
            f"{BINANCE_FAPI}/fapi/v1/premiumIndexKlines",
            {"symbol": symbol, "interval": "4h", "limit": min(1500, lookback_bars)},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = [
            {"open_time": int(item[0]), "symbol": symbol, "close": float(item[4])}
            for item in raw
            if int(item[0]) < cutoff
        ]
        return pd.DataFrame(rows)

    def _gate_premium(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        contract = _gate_contract(symbol)
        status, raw = self._get(
            f"{GATE}/api/v4/futures/usdt/premium_index",
            {"contract": contract, "interval": "4h", "limit": min(1000, lookback_bars)},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = []
        for item in raw:
            open_time = int(item["t"]) * 1000
            if open_time >= cutoff:
                continue
            rows.append({"open_time": open_time, "symbol": symbol, "close": float(item["c"])})
        return pd.DataFrame(rows)

    def _okx_premium(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        mark = self._okx_series(f"{OKX}/api/v5/market/history-mark-price-candles", _okx_swap(symbol), lookback_bars)
        index = self._okx_series(f"{OKX}/api/v5/market/history-index-candles", _okx_index(symbol), lookback_bars)
        if mark.empty or index.empty:
            return pd.DataFrame()
        merged = mark.merge(index, on="open_time", suffixes=("_mark", "_index"))
        rows = []
        for row in merged.itertuples(index=False):
            idx = float(row.close_index)
            if idx <= 0:
                continue
            rows.append({"open_time": int(row.open_time), "symbol": symbol, "close": float(row.close_mark) / idx - 1.0})
        return pd.DataFrame(rows)

    def _okx_series(self, url: str, inst: str, lookback_bars: int) -> pd.DataFrame:
        rows = []
        after = None
        cutoff = _closed_cutoff_ms()
        while len(rows) < lookback_bars:
            params: dict[str, Any] = {"instId": inst, "bar": "4H", "limit": "100"}
            if after is not None:
                params["after"] = str(after)
            status, raw = self._get(url, params)
            if status != 200 or not raw or raw.get("code") != "0" or not raw.get("data"):
                break
            batch = raw["data"]
            for item in batch:
                open_time = int(item[0])
                if open_time >= cutoff:
                    continue
                rows.append({"open_time": open_time, "close": float(item[4])})
            after = int(batch[-1][0])
            if len(batch) < 100:
                break
        return pd.DataFrame(rows)

    def _binance_funding(self, symbol: str) -> pd.DataFrame:
        status, raw = self._get(f"{BINANCE_FAPI}/fapi/v1/fundingRate", {"symbol": symbol, "limit": 1000})
        if status != 200 or not raw:
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {"funding_time": int(item["fundingTime"]), "symbol": symbol, "funding_rate": float(item["fundingRate"])}
                for item in raw
            ]
        )

    def _gate_funding(self, symbol: str) -> pd.DataFrame:
        contract = _gate_contract(symbol)
        status, raw = self._get(
            f"{GATE}/api/v4/futures/usdt/funding_rate",
            {"contract": contract, "limit": 1000},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {"funding_time": int(item["t"]) * 1000, "symbol": symbol, "funding_rate": float(item["r"])}
                for item in raw
            ]
        )

    def _okx_funding(self, symbol: str) -> pd.DataFrame:
        status, raw = self._get(
            f"{OKX}/api/v5/public/funding-rate-history",
            {"instId": _okx_swap(symbol), "limit": "100"},
        )
        if status != 200 or not raw or raw.get("code") != "0":
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {
                    "funding_time": int(item["fundingTime"]),
                    "symbol": symbol,
                    "funding_rate": float(item["fundingRate"]),
                }
                for item in raw.get("data", [])
            ]
        )

    def _kucoin_funding(self, symbol: str) -> pd.DataFrame:
        ksym = _kucoin_symbol(symbol)
        end = _now_ms()
        start = end - 120 * 24 * 60 * 60 * 1000
        status, raw = self._get(
            f"{KUCOIN}/api/v1/contract/funding-rates",
            {"symbol": ksym, "from": start, "to": end},
        )
        if status != 200 or not raw or not raw.get("data"):
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {"funding_time": int(item["timepoint"]), "symbol": symbol, "funding_rate": float(item["fundingRate"])}
                for item in raw["data"]
            ]
        )

    def _binance_oi(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        status, raw = self._get(
            f"{BINANCE_FAPI}/futures/data/openInterestHist",
            {"symbol": symbol, "period": "4h", "limit": min(500, lookback_bars)},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {
                    "open_time": int(item["timestamp"]),
                    "symbol": symbol,
                    "sum_open_interest": float(item["sumOpenInterest"]),
                }
                for item in raw
            ]
        )

    def _gate_oi(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        contract = _gate_contract(symbol)
        status, raw = self._get(
            f"{GATE}/api/v4/futures/usdt/contract_stats",
            {"contract": contract, "interval": "4h", "limit": min(1000, lookback_bars)},
        )
        if status != 200 or not raw:
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = []
        for item in raw:
            open_time = int(item["time"]) * 1000
            # Gate stats timestamps can sit on the bar close; align down to 4H open.
            open_time = open_time - (open_time % FOUR_H_MS)
            if open_time >= cutoff:
                continue
            rows.append(
                {
                    "open_time": open_time,
                    "symbol": symbol,
                    "sum_open_interest": float(item.get("open_interest", 0.0)),
                }
            )
        return pd.DataFrame(rows)

    def _okx_oi(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        status, raw = self._get(
            f"{OKX}/api/v5/rubik/stat/contracts/open-interest-history",
            {"instId": _okx_swap(symbol), "period": "4H"},
        )
        if status != 200 or not raw or raw.get("code") != "0":
            return pd.DataFrame()
        cutoff = _closed_cutoff_ms()
        rows = []
        for item in raw.get("data", [])[:lookback_bars]:
            open_time = int(item[0])
            if open_time >= cutoff:
                continue
            rows.append({"open_time": open_time, "symbol": symbol, "sum_open_interest": float(item[1])})
        return pd.DataFrame(rows)


def _okx_swap(symbol: str) -> str:
    alias = VENUE_SYMBOL_ALIASES.get(symbol, {}).get("okx_swap")
    return alias if alias else f"{symbol.replace('USDT', '')}-USDT-SWAP"


def _okx_index(symbol: str) -> str:
    alias = VENUE_SYMBOL_ALIASES.get(symbol, {}).get("okx_index")
    return alias if alias else f"{symbol.replace('USDT', '')}-USDT"


def _concat_or_empty(frames: list[pd.DataFrame], columns: list[str]) -> pd.DataFrame:
    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)


def _cached_or_empty(cached: pd.DataFrame | None, columns: list[str]) -> pd.DataFrame:
    if cached is not None and not cached.empty:
        return cached
    return pd.DataFrame(columns=columns)


def _last_cached_dvol_value(cached: pd.DataFrame | None) -> float | None:
    if cached is None or cached.empty or "btc_dvol_close" not in cached.columns:
        return None
    series = pd.to_numeric(cached["btc_dvol_close"], errors="coerce").dropna()
    if series.empty:
        return None
    return float(series.iloc[-1])


def _fetch_dvol_preserving_cache(
    client: ResilientPublicClient,
    cached_dvol: pd.DataFrame | None,
) -> tuple[pd.DataFrame, str]:
    """Fetch Deribit DVOL, or keep the last cached series for causal VRP/basis alignment."""
    print("PAPER TRADING fetch Deribit DVOL", flush=True)
    try:
        dvol = client.fetch_dvol(start_ms=dvol_incremental_start_ms(cached_dvol))
        if dvol is None or dvol.empty:
            raise RuntimeError("Deribit DVOL fetch returned no rows")
        return dvol, DVOL_STATUS_FRESH
    except Exception as exc:
        carried = _cached_or_empty(cached_dvol, ["open_time", "btc_dvol_close"])
        last_value = _last_cached_dvol_value(carried)
        message = (
            "PAPER TRADING Deribit DVOL unavailable; preserving freshly fetched "
            "OHLCV/funding and carrying forward last cached DVOL "
            f"last_btc_dvol_close={last_value} error={exc}"
        )
        LOGGER.warning(message)
        print(message, flush=True)
        return carried, DVOL_STATUS_CACHED


def _upsert_frames(
    cache: ParquetCache,
    frames: dict[str, pd.DataFrame],
    names: tuple[str, ...],
) -> dict[str, pd.DataFrame]:
    merged: dict[str, pd.DataFrame] = {}
    for name in names:
        keys = FRAME_UPSERT_KEYS[name]
        df = frames[name]
        if df is not None and not df.empty:
            merged[name] = cache.upsert(name, df, keys)
            continue
        existing = cache.load(name)
        merged[name] = existing if existing is not None else df
    return merged


def refresh_universe_resilient(
    symbols: list[str] | tuple[str, ...],
    lookback_bars: int = FULL_LOOKBACK_BARS,
    cache: ParquetCache | None = None,
    timeout_s: float = 20.0,
    max_retries: int = 4,
) -> dict[str, Any]:
    client = ResilientPublicClient(timeout_s=timeout_s, max_retries=max_retries)
    cached = {name: (cache.load(name) if cache is not None else None) for name in FRAME_UPSERT_KEYS}
    klines, premium, funding, metrics = [], [], [], []
    errors: list[str] = []
    # Probe Binance once so a US/geo-blocked runner does not retry fapi for every symbol.
    try:
        client._binance_klines("BTCUSDT", 2)
    except Exception:
        client.binance_blocked = True
    for i, symbol in enumerate(symbols, start=1):
        if symbol in V7_DELISTED_SYMBOLS:
            print(
                f"PAPER TRADING skip delisted V7 symbol {symbol} "
                "(Binance USD-M delisted/migrated; not substituting SUSDT/SKYUSDT)",
                flush=True,
            )
            continue
        kline_bars = incremental_lookback_bars(
            cached["klines_4h"], symbol=symbol, time_col="open_time", full_lookback=lookback_bars
        )
        premium_bars = incremental_lookback_bars(
            cached["premium_4h"], symbol=symbol, time_col="open_time", full_lookback=lookback_bars
        )
        oi_bars = incremental_lookback_bars(
            cached["metrics_4h"], symbol=symbol, time_col="open_time", full_lookback=lookback_bars
        )
        mode = "incremental" if max(kline_bars, premium_bars, oi_bars) < lookback_bars else "full"
        print(
            f"PAPER TRADING fetch {i}/{len(symbols)} {symbol} {mode} "
            f"lookback={kline_bars}/{premium_bars}/{oi_bars}",
            flush=True,
        )
        try:
            pack = client.fetch_symbol(
                symbol,
                lookback_bars=lookback_bars,
                kline_bars=kline_bars,
                premium_bars=premium_bars,
                oi_bars=oi_bars,
            )
        except Exception as exc:
            errors.append(f"{symbol}: {exc}")
            continue
        klines.append(pack["klines"])
        if not pack["premium"].empty:
            premium.append(pack["premium"])
        if not pack["funding"].empty:
            funding.append(pack["funding"])
        if not pack["oi"].empty:
            metrics.append(pack["oi"])
    cached_klines = cached["klines_4h"]
    if not klines and (cached_klines is None or cached_klines.empty):
        raise RuntimeError("No public 4H klines fetched: " + "; ".join(errors[:8]))
    fresh = {
        "klines_4h": _concat_or_empty(
            klines,
            ["open_time", "symbol", "open", "high", "low", "close", "volume", "close_time", "quote_volume"],
        ),
        "premium_4h": _concat_or_empty(premium, ["open_time", "symbol", "close"]),
        "funding": _concat_or_empty(funding, ["funding_time", "symbol", "funding_rate"]),
        "metrics_4h": _concat_or_empty(metrics, ["open_time", "symbol", "sum_open_interest"]),
        "errors": errors,
    }
    if cache is None:
        if not klines:
            raise RuntimeError("No public 4H klines fetched: " + "; ".join(errors[:8]))
        dvol, dvol_status = _fetch_dvol_preserving_cache(client, cached["dvol"])
        fresh["dvol"] = dvol
        fresh["dvol_status"] = dvol_status
        return fresh
    # Persist primary 38-pair OHLCV/funding before the secondary Deribit call so a
    # DVOL failure cannot discard bars that already downloaded successfully.
    merged: dict[str, pd.DataFrame] = {"errors": errors}
    merged.update(_upsert_frames(cache, fresh, PRIMARY_FRAME_NAMES))
    if merged["klines_4h"] is None or merged["klines_4h"].empty:
        raise RuntimeError("No public 4H klines fetched: " + "; ".join(errors[:8]))
    dvol, dvol_status = _fetch_dvol_preserving_cache(client, cache.load("dvol"))
    merged.update(_upsert_frames(cache, {"dvol": dvol}, ("dvol",)))
    merged["dvol_status"] = dvol_status
    return merged
