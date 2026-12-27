"""Causal extra arrays for V7 E1, E4, NewList, and CalmLowVol."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS
from superfusion.data.market import MarketData
from superfusion.paper.leakfree import qvol_lag1


def _atr14_pct(mkt: MarketData) -> np.ndarray:
    high, low, close = mkt.high, mkt.low, mkt.close
    prev_c = np.vstack([np.full((1, mkt.n_s), np.nan), close[:-1, :]])
    tr = np.nanmax(np.stack([high - low, np.abs(high - prev_c), np.abs(low - prev_c)], axis=0), axis=0)
    atr14 = pd.DataFrame(tr).rolling(14, min_periods=8).mean().to_numpy(dtype=np.float64)
    return np.where(np.isfinite(close) & (close > 0.0), atr14 / close, np.nan)


def build_v7_extra_arrays(mkt: MarketData) -> dict[str, np.ndarray]:
    close = mkt.close
    n_t, n_s = close.shape
    qv = qvol_lag1(mkt)
    ret_7d = np.full((n_t, n_s), np.nan, dtype=np.float64)
    vol_7d = np.full((n_t, n_s), np.nan, dtype=np.float64)
    logret = np.full((n_t, n_s), np.nan, dtype=np.float64)
    ok = np.isfinite(close[1:]) & np.isfinite(close[:-1]) & (close[:-1] > 0) & (close[1:] > 0)
    logret[1:] = np.where(ok, np.log(np.where(ok, close[1:] / np.where(ok, close[:-1], 1.0), 1.0)), np.nan)
    ret_7d[42:] = close[42:] / close[:-42] - 1.0
    for ti in range(42, n_t):
        window = logret[ti - 41 : ti + 1]
        vol_7d[ti] = np.nanstd(window, axis=0, ddof=1)

    qv_24h = pd.DataFrame(qv).rolling(6, min_periods=3).sum().to_numpy(dtype=np.float64)
    qv_30d_day = pd.DataFrame(qv).rolling(180, min_periods=30).mean().to_numpy(dtype=np.float64) * 6.0

    disp = np.full(n_t, np.nan, dtype=np.float64)
    for ti in range(n_t):
        row = ret_7d[ti]
        finite = row[np.isfinite(row)]
        if finite.size >= 10:
            disp[ti] = float(np.std(finite, ddof=1))
    disp_med60 = pd.Series(disp).rolling(60, min_periods=20).median().shift(1).to_numpy(dtype=np.float64)

    prem = mkt.premium
    prem_close = prem.copy()
    prem_z = np.full_like(prem, np.nan)
    for si in range(n_s):
        series = pd.Series(prem[:, si])
        mu = series.rolling(42, min_periods=18).mean()
        sd = series.rolling(42, min_periods=18).std()
        prem_z[:, si] = ((series - mu) / sd.replace(0.0, np.nan)).to_numpy(dtype=np.float64)

    btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)
    btc = close[:, btc_si]
    btc_lr = np.full(n_t, np.nan, dtype=np.float64)
    bok = np.isfinite(btc[1:]) & np.isfinite(btc[:-1]) & (btc[:-1] > 0) & (btc[1:] > 0)
    btc_lr[1:] = np.where(bok, np.log(btc[1:] / btc[:-1]), np.nan)
    btc_rv20d = np.full(n_t, np.nan, dtype=np.float64)
    for ti in range(120, n_t):
        window = btc_lr[ti - 119 : ti + 1]
        if np.isfinite(window).sum() >= 80:
            btc_rv20d[ti] = float(np.std(window[np.isfinite(window)], ddof=1) * math.sqrt(2190.0))

    first_ti = np.full(n_s, -1, dtype=np.int32)
    for si in range(n_s):
        finite = np.where(np.isfinite(close[:, si]) & (close[:, si] > 0.0))[0]
        if finite.size:
            first_ti[si] = int(finite[0])

    return {
        "atr14": _atr14_pct(mkt),
        "ret_7d": ret_7d,
        "vol_7d": vol_7d,
        "qv_24h": qv_24h,
        "qv_30d_day": qv_30d_day,
        "disp": disp,
        "disp_med60": disp_med60,
        "prem_close": prem_close,
        "prem_z": prem_z,
        "btc_rv20d": btc_rv20d,
        "first_ti": first_ti,
        "day_id": (mkt.times // DAY_MS).astype(np.int64),
    }
