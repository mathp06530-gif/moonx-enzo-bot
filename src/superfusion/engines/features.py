"""Causal V4 feature pipeline on closed 4H bars."""

from __future__ import annotations

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS, FOUR_H_MS
from superfusion.data.market import MarketData

FEATURE_COLS = [
    "ret_4h",
    "ret_1d",
    "ret_3d",
    "ret_7d",
    "ret_14d",
    "atr14_pct",
    "funding_last",
    "funding_7d",
    "oi_chg_4h",
    "premium",
    "vol_ratio",
    "btc_ret_7d",
    "btc_ret_14d",
    "rel_btc_7d",
]


def _pct(close: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(close, np.nan, dtype=np.float64)
    out[k:] = close[k:] / close[:-k] - 1.0
    return out


def build_feature_frame(mkt: MarketData) -> pd.DataFrame:
    close = mkt.close
    n_t, n_s = close.shape
    btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)
    ret_4h = _pct(close, 1)
    ret_1d = _pct(close, 6)
    ret_3d = _pct(close, 18)
    ret_7d = _pct(close, 42)
    ret_14d = _pct(close, 84)

    prev_c = np.vstack([np.full((1, n_s), np.nan), close[:-1, :]])
    tr = np.nanmax(
        np.stack([mkt.high - mkt.low, np.abs(mkt.high - prev_c), np.abs(mkt.low - prev_c)], axis=0),
        axis=0,
    )
    atr14 = pd.DataFrame(tr).rolling(84, min_periods=24).mean().to_numpy()
    atr14_pct = np.where(np.isfinite(close) & (close > 0), atr14 / close, np.nan)

    oi = mkt.open_interest
    oi_chg = np.full((n_t, n_s), np.nan)
    ok = np.isfinite(oi[1:]) & np.isfinite(oi[:-1]) & (oi[:-1] > 0)
    oi_chg[1:] = np.where(ok, oi[1:] / np.where(ok, oi[:-1], 1.0) - 1.0, np.nan)

    vol_med = pd.DataFrame(mkt.qvol).shift(1).rolling(42, min_periods=18).median().to_numpy()
    vol_ratio = np.where(np.isfinite(vol_med) & (vol_med > 0), mkt.qvol / vol_med, np.nan)
    fund_7d = pd.DataFrame(mkt.fund).rolling(42, min_periods=12).sum().to_numpy()

    rows = []
    for ti in range(n_t):
        t_ms = int(mkt.times[ti])
        for si, sym in enumerate(mkt.symbols):
            if not np.isfinite(close[ti, si]):
                continue
            rows.append(
                {
                    "open_time": t_ms,
                    "symbol": sym,
                    "si": si,
                    "close": float(close[ti, si]),
                    "ret_4h": float(ret_4h[ti, si]) if np.isfinite(ret_4h[ti, si]) else np.nan,
                    "ret_1d": float(ret_1d[ti, si]) if np.isfinite(ret_1d[ti, si]) else np.nan,
                    "ret_3d": float(ret_3d[ti, si]) if np.isfinite(ret_3d[ti, si]) else np.nan,
                    "ret_7d": float(ret_7d[ti, si]) if np.isfinite(ret_7d[ti, si]) else np.nan,
                    "ret_14d": float(ret_14d[ti, si]) if np.isfinite(ret_14d[ti, si]) else np.nan,
                    "atr14_pct": float(atr14_pct[ti, si]) if np.isfinite(atr14_pct[ti, si]) else np.nan,
                    "funding_last": float(mkt.fund[ti, si]),
                    "funding_7d": float(fund_7d[ti, si]) if np.isfinite(fund_7d[ti, si]) else np.nan,
                    "oi_chg_4h": float(oi_chg[ti, si]) if np.isfinite(oi_chg[ti, si]) else np.nan,
                    "premium": float(mkt.premium[ti, si]) if np.isfinite(mkt.premium[ti, si]) else np.nan,
                    "vol_ratio": float(vol_ratio[ti, si]) if np.isfinite(vol_ratio[ti, si]) else np.nan,
                    "btc_ret_7d": float(ret_7d[ti, btc_si]) if np.isfinite(ret_7d[ti, btc_si]) else np.nan,
                    "btc_ret_14d": float(ret_14d[ti, btc_si]) if np.isfinite(ret_14d[ti, btc_si]) else np.nan,
                    "rel_btc_7d": (
                        float(ret_7d[ti, si] - ret_7d[ti, btc_si])
                        if np.isfinite(ret_7d[ti, si]) and np.isfinite(ret_7d[ti, btc_si])
                        else np.nan
                    ),
                    "adv_30d": float(mkt.adv30[ti, si]) if np.isfinite(mkt.adv30[ti, si]) else np.nan,
                    "fwd_14d": (
                        float(close[ti + 84, si] / close[ti, si] - 1.0)
                        if ti + 84 < n_t and np.isfinite(close[ti + 84, si]) and close[ti, si] > 0
                        else np.nan
                    ),
                }
            )
    return pd.DataFrame(rows)


def build_regime_frame(mkt: MarketData) -> pd.DataFrame:
    btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)
    close = mkt.close
    btc = pd.Series(close[:, btc_si])
    sma200 = btc.rolling(200 * 6, min_periods=60).mean()  # 200 calendar days of 4H bars
    ema20 = btc.ewm(span=20 * 6, adjust=False, min_periods=20).mean()
    ret_7d = btc.pct_change(42)
    ret_14d = btc.pct_change(84)
    # Alt breadth: share of alts above their own 50-day SMA.
    above = []
    for si in range(mkt.n_s):
        s = pd.Series(close[:, si])
        sma = s.rolling(50 * 6, min_periods=30).mean()
        above.append((s >= sma).astype(float).to_numpy())
    breadth = np.nanmean(np.vstack(above), axis=0)
    prev_c = np.concatenate([[np.nan], close[:-1, btc_si]])
    tr = np.nanmax(
        np.vstack(
            [
                mkt.high[:, btc_si] - mkt.low[:, btc_si],
                np.abs(mkt.high[:, btc_si] - prev_c),
                np.abs(mkt.low[:, btc_si] - prev_c),
            ]
        ),
        axis=0,
    )
    btc_atr = pd.Series(tr).rolling(84, min_periods=24).mean().to_numpy() / np.where(
        close[:, btc_si] > 0, close[:, btc_si], np.nan
    )
    return pd.DataFrame(
        {
            "open_time": mkt.times.astype(np.int64),
            "btc_close": close[:, btc_si],
            "btc_sma200": sma200.to_numpy(),
            "btc_ema20": ema20.to_numpy(),
            "btc_ret_7d": ret_7d.to_numpy(),
            "btc_ret_14d": ret_14d.to_numpy(),
            "alt_breadth50": breadth,
            "btc_atr14_pct": btc_atr,
            "is_day_close": ((mkt.times + FOUR_H_MS) % DAY_MS) == 0,
        }
    )
