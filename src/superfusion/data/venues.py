"""Geo-resilient public perpetual market data. No API keys, no order endpoints."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd
import requests

from superfusion.constants import FOUR_H_MS, PAPER_TRADING_LABEL
from superfusion.safety import assert_paper_only

OKX = "https://www.okx.com"
GATE = "https://api.gateio.ws"
KUCOIN = "https://api-futures.kucoin.com"
BINANCE_FAPI = "https://fapi.binance.com"
DERIBIT = "https://www.deribit.com/api/v2"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _closed_cutoff_ms() -> int:
    now = _now_ms()
    return now - (now % FOUR_H_MS)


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

    def fetch_symbol(self, symbol: str, lookback_bars: int = 1400) -> dict[str, pd.DataFrame]:
        klines = self._klines(symbol, lookback_bars)
        if klines.empty:
            raise RuntimeError(f"No public 4H klines for {symbol}")
        return {
            "klines": klines,
            "premium": self._premium(symbol, lookback_bars),
            "funding": self._funding(symbol),
            "oi": self._open_interest(symbol, lookback_bars),
        }

    def fetch_dvol(self) -> pd.DataFrame:
        end_ms = _now_ms()
        start_ms = end_ms - 400 * 24 * 60 * 60 * 1000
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
            raise RuntimeError("Deribit DVOL fetch failed")
        rows = [
            {"open_time": int(item[0]), "btc_dvol_close": float(item[4])}
            for item in raw.get("result", {}).get("data", [])
        ]
        return pd.DataFrame(rows)

    def _klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        fetchers = [self._gate_klines, self._okx_klines, self._kucoin_klines]
        if not self.binance_blocked:
            fetchers.append(self._binance_klines)
        for fetcher in fetchers:
            try:
                df = fetcher(symbol, lookback_bars)
            except Exception:
                continue
            if df is not None and not df.empty:
                return df
        return pd.DataFrame()

    def _premium(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        fetchers = [self._gate_premium, self._okx_premium]
        if not self.binance_blocked:
            fetchers.append(self._binance_premium)
        for fetcher in fetchers:
            try:
                df = fetcher(symbol, lookback_bars)
            except Exception:
                continue
            if df is not None and not df.empty:
                return df
        return pd.DataFrame(columns=["open_time", "symbol", "close"])

    def _funding(self, symbol: str) -> pd.DataFrame:
        fetchers = [self._gate_funding, self._okx_funding, self._kucoin_funding]
        if not self.binance_blocked:
            fetchers.append(self._binance_funding)
        for fetcher in fetchers:
            try:
                df = fetcher(symbol)
            except Exception:
                continue
            if df is not None and not df.empty:
                return df
        return pd.DataFrame(columns=["funding_time", "symbol", "funding_rate"])

    def _open_interest(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        fetchers = [self._gate_oi, self._okx_oi]
        if not self.binance_blocked:
            fetchers.append(self._binance_oi)
        for fetcher in fetchers:
            try:
                df = fetcher(symbol, lookback_bars)
            except Exception:
                continue
            if df is not None and not df.empty:
                return df
        return pd.DataFrame(columns=["open_time", "symbol", "sum_open_interest"])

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
                }
            )
        return pd.DataFrame(rows)

    def _gate_klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        contract = symbol.replace("USDT", "_USDT")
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
        return pd.DataFrame(rows)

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
        return pd.DataFrame(rows).drop_duplicates("open_time").sort_values("open_time")

    def _kucoin_klines(self, symbol: str, lookback_bars: int) -> pd.DataFrame:
        ksym = "XBTUSDTM" if symbol == "BTCUSDT" else f"{symbol}M"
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
        return pd.DataFrame(rows)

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
        contract = symbol.replace("USDT", "_USDT")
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
        contract = symbol.replace("USDT", "_USDT")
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
        ksym = "XBTUSDTM" if symbol == "BTCUSDT" else f"{symbol}M"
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
        contract = symbol.replace("USDT", "_USDT")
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
    return f"{symbol.replace('USDT', '')}-USDT-SWAP"


def _okx_index(symbol: str) -> str:
    return f"{symbol.replace('USDT', '')}-USDT"


def refresh_universe_resilient(symbols: list[str] | tuple[str, ...], lookback_bars: int = 1400) -> dict[str, pd.DataFrame]:
    client = ResilientPublicClient()
    klines, premium, funding, metrics = [], [], [], []
    errors: list[str] = []
    # Probe Binance once so a US/geo-blocked runner does not retry fapi for every symbol.
    try:
        client._binance_klines("BTCUSDT", 2)
    except Exception:
        client.binance_blocked = True
    for i, symbol in enumerate(symbols, start=1):
        print(f"PAPER TRADING fetch {i}/{len(symbols)} {symbol}", flush=True)
        try:
            pack = client.fetch_symbol(symbol, lookback_bars=lookback_bars)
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
    if not klines:
        raise RuntimeError("No public 4H klines fetched: " + "; ".join(errors[:8]))
    dvol = client.fetch_dvol()
    return {
        "klines_4h": pd.concat(klines, ignore_index=True),
        "premium_4h": pd.concat(premium, ignore_index=True) if premium else pd.DataFrame(columns=["open_time", "symbol", "close"]),
        "funding": pd.concat(funding, ignore_index=True) if funding else pd.DataFrame(columns=["funding_time", "symbol", "funding_rate"]),
        "metrics_4h": pd.concat(metrics, ignore_index=True) if metrics else pd.DataFrame(columns=["open_time", "symbol", "sum_open_interest"]),
        "dvol": dvol,
        "errors": errors,
    }
