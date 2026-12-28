"""Public Binance USD-M and Deribit market-data client. No authenticated endpoints."""

from __future__ import annotations

import time
from typing import Any

import pandas as pd
import requests

from superfusion.constants import BINANCE_FAPI, DERIBIT_API, PAPER_TRADING_LABEL
from superfusion.data.cache import ParquetCache
from superfusion.safety import assert_paper_only


class PublicMarketDataClient:
    """Fetches public klines, premium, funding, open interest, and DVOL."""

    def __init__(
        self,
        cache: ParquetCache,
        timeout_s: float = 20.0,
        max_retries: int = 5,
        session: requests.Session | None = None,
    ) -> None:
        assert_paper_only()
        self.cache = cache
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": f"superfusion-{PAPER_TRADING_LABEL}"})

    def _get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        last_err: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout_s)
                if resp.status_code in {418, 429, 500, 502, 503, 504}:
                    raise requests.HTTPError(f"retryable status {resp.status_code}", response=resp)
                resp.raise_for_status()
                return resp.json()
            except (requests.RequestException, ValueError) as exc:
                last_err = exc
                time.sleep(min(8.0, 0.4 * (2**attempt)))
        raise RuntimeError(f"Public market-data request failed: {url}") from last_err

    def fetch_klines(self, symbol: str, interval: str = "4h", limit: int = 1500) -> pd.DataFrame:
        raw = self._get(
            f"{BINANCE_FAPI}/fapi/v1/klines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
        rows = []
        for item in raw:
            rows.append(
                {
                    "open_time": int(item[0]),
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

    def fetch_premium_klines(self, symbol: str, interval: str = "4h", limit: int = 1500) -> pd.DataFrame:
        raw = self._get(
            f"{BINANCE_FAPI}/fapi/v1/premiumIndexKlines",
            {"symbol": symbol, "interval": interval, "limit": limit},
        )
        rows = [
            {
                "open_time": int(item[0]),
                "symbol": symbol,
                "close": float(item[4]),
            }
            for item in raw
        ]
        return pd.DataFrame(rows)

    def fetch_funding(self, symbol: str, limit: int = 1000) -> pd.DataFrame:
        raw = self._get(
            f"{BINANCE_FAPI}/fapi/v1/fundingRate",
            {"symbol": symbol, "limit": limit},
        )
        rows = [
            {
                "funding_time": int(item["fundingTime"]),
                "symbol": symbol,
                "funding_rate": float(item["fundingRate"]),
            }
            for item in raw
        ]
        return pd.DataFrame(rows)

    def fetch_open_interest(self, symbol: str, period: str = "4h", limit: int = 500) -> pd.DataFrame:
        raw = self._get(
            f"{BINANCE_FAPI}/futures/data/openInterestHist",
            {"symbol": symbol, "period": period, "limit": limit},
        )
        rows = [
            {
                "open_time": int(item["timestamp"]),
                "symbol": symbol,
                "sum_open_interest": float(item["sumOpenInterest"]),
            }
            for item in raw
        ]
        return pd.DataFrame(rows)

    def fetch_dvol(self, currency: str = "BTC", resolution: str = "3600") -> pd.DataFrame:
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - 400 * 24 * 60 * 60 * 1000
        raw = self._get(
            f"{DERIBIT_API}/public/get_volatility_index_data",
            {
                "currency": currency,
                "start_timestamp": start_ms,
                "end_timestamp": end_ms,
                "resolution": resolution,
            },
        )
        data = raw.get("result", {}).get("data", [])
        rows = [{"open_time": int(item[0]), "btc_dvol_close": float(item[4])} for item in data]
        return pd.DataFrame(rows)

    def refresh_universe(self, symbols: list[str] | tuple[str, ...]) -> dict[str, pd.DataFrame]:
        klines, premium, funding, metrics = [], [], [], []
        for symbol in symbols:
            klines.append(self.fetch_klines(symbol))
            premium.append(self.fetch_premium_klines(symbol))
            funding.append(self.fetch_funding(symbol))
            try:
                metrics.append(self.fetch_open_interest(symbol))
            except RuntimeError:
                continue
        out = {
            "klines_4h": self.cache.upsert("klines_4h", pd.concat(klines, ignore_index=True), ["symbol", "open_time"]),
            "premium_4h": self.cache.upsert("premium_4h", pd.concat(premium, ignore_index=True), ["symbol", "open_time"]),
            "funding": self.cache.upsert("funding", pd.concat(funding, ignore_index=True), ["symbol", "funding_time"]),
        }
        if metrics:
            out["metrics_4h"] = self.cache.upsert(
                "metrics_4h", pd.concat(metrics, ignore_index=True), ["symbol", "open_time"]
            )
        else:
            cached = self.cache.load("metrics_4h")
            out["metrics_4h"] = cached if cached is not None else pd.DataFrame(
                columns=["open_time", "symbol", "sum_open_interest"]
            )
        try:
            dvol = self.fetch_dvol()
            if dvol is None or dvol.empty:
                raise RuntimeError("Deribit DVOL fetch returned no rows")
            out["dvol"] = self.cache.upsert("dvol", dvol, ["open_time"])
        except Exception as exc:
            cached = self.cache.load("dvol")
            print(
                "PAPER TRADING Deribit DVOL unavailable; preserving freshly fetched "
                f"OHLCV/funding and carrying forward last cached DVOL error={exc}",
                flush=True,
            )
            out["dvol"] = cached if cached is not None else pd.DataFrame(
                columns=["open_time", "btc_dvol_close"]
            )
        return out
