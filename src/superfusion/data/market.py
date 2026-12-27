"""Aligned 4H market arrays for Super-Fusion engines."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS, FOUR_H_MS, MIN_ADV_USD
from superfusion.data.cache import ParquetCache
from superfusion.data.fixtures import write_fixtures
from superfusion.data.venues import refresh_universe_resilient
from superfusion.universe import UNIVERSE_40, symbol_index


@dataclass
class MarketData:
    symbols: list[str]
    times: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    fund: np.ndarray
    qvol: np.ndarray
    adv30: np.ndarray
    sigma4h: np.ndarray
    open_interest: np.ndarray
    premium: np.ndarray
    dvol_times: np.ndarray
    dvol_vals: np.ndarray
    sym_to_idx: dict[str, int]
    taker_buy_qvol: np.ndarray | None = None
    qvol_lag1: np.ndarray | None = None

    @property
    def n_t(self) -> int:
        return int(self.times.shape[0])

    @property
    def n_s(self) -> int:
        return int(len(self.symbols))

    def last_closed_index(self) -> int:
        return self.n_t - 1


def _pivot(df: pd.DataFrame, times: np.ndarray, symbols: list[str], value: str) -> np.ndarray:
    out = np.full((len(times), len(symbols)), np.nan, dtype=np.float64)
    if df is None or df.empty:
        return out
    t_map = {int(t): i for i, t in enumerate(times)}
    s_map = {s: i for i, s in enumerate(symbols)}
    for row in df.itertuples(index=False):
        ti = t_map.get(int(row.open_time))
        si = s_map.get(row.symbol)
        if ti is None or si is None:
            continue
        out[ti, si] = float(getattr(row, value))
    return out


def _funding_on_4h(funding: pd.DataFrame, times: np.ndarray, symbols: list[str]) -> np.ndarray:
    """Map 8H funding onto the 4H grid. Non-funding bars stay 0."""
    out = np.zeros((len(times), len(symbols)), dtype=np.float64)
    if funding is None or funding.empty:
        return out
    t_map = {int(t): i for i, t in enumerate(times)}
    s_map = {s: i for i, s in enumerate(symbols)}
    for row in funding.itertuples(index=False):
        ft = int(row.funding_time)
        # Align funding timestamp down to the containing 4H open.
        bar = ft - (ft % FOUR_H_MS)
        ti = t_map.get(bar)
        si = s_map.get(row.symbol)
        if ti is None or si is None:
            continue
        out[ti, si] = float(row.funding_rate)
    return out


def _adv_and_sigma(close: np.ndarray, qvol: np.ndarray, times: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n_t, n_s = close.shape
    adv = np.full((n_t, n_s), np.nan, dtype=np.float64)
    sigma = np.full((n_t, n_s), np.nan, dtype=np.float64)
    day_id = times // DAY_MS
    for si in range(n_s):
        daily = {}
        for ti in range(n_t):
            d = int(day_id[ti])
            daily.setdefault(d, 0.0)
            if np.isfinite(qvol[ti, si]):
                daily[d] += float(qvol[ti, si])
        days = sorted(daily)
        daily_qv = np.array([daily[d] for d in days], dtype=np.float64)
        adv_d = pd.Series(daily_qv).rolling(30, min_periods=10).mean().shift(1).to_numpy()
        day_to_adv = {d: adv_d[i] for i, d in enumerate(days)}
        for ti in range(n_t):
            adv[ti, si] = day_to_adv.get(int(day_id[ti]), np.nan)
        rets = pd.Series(close[:, si]).pct_change()
        sigma[:, si] = rets.rolling(42, min_periods=12).std().to_numpy()
    return adv, sigma


def build_market_from_frames(
    frames: dict[str, pd.DataFrame],
    symbols: list[str] | tuple[str, ...] | None = None,
) -> MarketData:
    symbols = list(symbols) if symbols is not None else list(UNIVERSE_40)
    klines = frames["klines_4h"]
    klines = klines[klines["symbol"].isin(symbols)].copy()
    times = np.sort(klines["open_time"].unique().astype(np.int64))
    open_ = _pivot(klines, times, symbols, "open")
    high = _pivot(klines, times, symbols, "high")
    low = _pivot(klines, times, symbols, "low")
    close = _pivot(klines, times, symbols, "close")
    qvol = _pivot(klines, times, symbols, "quote_volume")
    if "taker_buy_quote_volume" in klines.columns:
        taker_buy_qvol = _pivot(klines, times, symbols, "taker_buy_quote_volume")
    else:
        taker_buy_qvol = np.full_like(qvol, np.nan)
    premium = _pivot(frames.get("premium_4h", pd.DataFrame()), times, symbols, "close")
    oi = _pivot(frames.get("metrics_4h", pd.DataFrame()), times, symbols, "sum_open_interest")
    fund = _funding_on_4h(frames.get("funding", pd.DataFrame()), times, symbols)
    adv30, sigma4h = _adv_and_sigma(close, qvol, times)
    qvol_lag1 = np.full_like(qvol, np.nan)
    if len(times) > 1:
        qvol_lag1[1:] = qvol[:-1]
    dvol = frames.get("dvol", pd.DataFrame(columns=["open_time", "btc_dvol_close"]))
    if dvol is None or dvol.empty:
        dvol_times = np.array([], dtype=np.int64)
        dvol_vals = np.array([], dtype=np.float64)
    else:
        dvol = dvol.dropna().sort_values("open_time").drop_duplicates("open_time")
        dvol_times = dvol["open_time"].to_numpy(dtype=np.int64)
        dvol_vals = dvol["btc_dvol_close"].to_numpy(dtype=np.float64)
    return MarketData(
        symbols=symbols,
        times=times,
        open=open_,
        high=high,
        low=low,
        close=close,
        fund=fund,
        qvol=qvol,
        adv30=adv30,
        sigma4h=sigma4h,
        open_interest=oi,
        premium=premium,
        dvol_times=dvol_times,
        dvol_vals=dvol_vals,
        sym_to_idx=symbol_index(symbols),
        taker_buy_qvol=taker_buy_qvol,
        qvol_lag1=qvol_lag1,
    )


def load_cached_frames(cache_dir: Path) -> dict[str, pd.DataFrame]:
    cache = ParquetCache(cache_dir)
    frames = {}
    for name in ("klines_4h", "premium_4h", "funding", "metrics_4h", "dvol"):
        df = cache.load(name)
        frames[name] = df if df is not None else pd.DataFrame()
    if frames["klines_4h"].empty:
        raise FileNotFoundError(f"No cached klines in {cache_dir}")
    return frames


def load_market_data(
    cache_dir: Path,
    symbols: list[str] | tuple[str, ...] | None = None,
    fixture_mode: bool = False,
    refresh: bool = True,
    timeout_s: float = 20.0,
    max_retries: int = 5,
) -> MarketData:
    symbols = list(symbols) if symbols is not None else list(UNIVERSE_40)
    cache_dir = Path(cache_dir)
    if fixture_mode:
        cache = ParquetCache(cache_dir)
        if cache.load("klines_4h") is None:
            write_fixtures(cache_dir, symbols=tuple(symbols) if symbols else UNIVERSE_40)
        frames = load_cached_frames(cache_dir)
        used = [s for s in symbols if s in set(frames["klines_4h"]["symbol"])]
        if not used:
            used = sorted(frames["klines_4h"]["symbol"].unique())
        return build_market_from_frames(frames, symbols=used)
    cache = ParquetCache(cache_dir)
    if refresh:
        try:
            # Incremental: reuse cached history and append only newly closed bars.
            refresh_universe_resilient(symbols, cache=cache)
        except Exception:
            # Fall back to cache if public APIs are unreachable.
            if cache.load("klines_4h") is None:
                raise
    frames = load_cached_frames(cache_dir)
    present = [s for s in symbols if s in set(frames["klines_4h"]["symbol"])]
    return build_market_from_frames(frames, symbols=present)


def eligible_mask(adv_row: np.ndarray, min_adv: float = MIN_ADV_USD) -> np.ndarray:
    return np.isfinite(adv_row) & (adv_row >= min_adv)
