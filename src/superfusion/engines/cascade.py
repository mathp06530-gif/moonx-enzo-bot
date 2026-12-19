"""Cascade_Drop6_OIFlush_24h_3x causal arrays and candidate selection."""

from __future__ import annotations

import numpy as np
import pandas as pd

from superfusion.constants import CASCADE_DROP, MIN_ADV_USD
from superfusion.data.market import MarketData


def build_cascade_arrays(mkt: MarketData) -> dict[str, np.ndarray]:
    n_t, n_s = mkt.close.shape
    high, low, close = mkt.high, mkt.low, mkt.close
    qvol = mkt.qvol
    oi = mkt.open_interest

    ret_4h = np.full((n_t, n_s), np.nan, dtype=np.float64)
    ret_4h[1:, :] = close[1:, :] / close[:-1, :] - 1.0

    oi_chg_4h = np.full((n_t, n_s), np.nan, dtype=np.float64)
    prev_oi = oi[:-1, :]
    ok_oi = np.isfinite(oi[1:, :]) & np.isfinite(prev_oi) & (prev_oi > 0.0)
    oi_chg_4h[1:, :] = np.where(ok_oi, oi[1:, :] / np.where(ok_oi, prev_oi, 1.0) - 1.0, np.nan)

    qv_df = pd.DataFrame(qvol)
    med_vol_7d = qv_df.shift(1).rolling(42, min_periods=18).median().to_numpy(dtype=np.float64)
    vol_ratio_7d = np.where(np.isfinite(med_vol_7d) & (med_vol_7d > 0.0), qvol / med_vol_7d, np.nan)

    prev_c = np.vstack([np.full((1, n_s), np.nan), close[:-1, :]])
    tr = np.nanmax(np.stack([high - low, np.abs(high - prev_c), np.abs(low - prev_c)], axis=0), axis=0)
    atr14 = pd.DataFrame(tr).rolling(84, min_periods=24).mean().to_numpy(dtype=np.float64)
    atr14_pct = np.where(np.isfinite(close) & (close > 0.0), atr14 / close, np.nan)

    return {
        "ret_4h": ret_4h,
        "oi_chg_4h": oi_chg_4h,
        "vol_ratio_7d": vol_ratio_7d,
        "atr14_pct": atr14_pct,
        "adv30": mkt.adv30,
    }


def cascade_candidates(
    casc: dict[str, np.ndarray],
    sig_ti: int,
    drop_thresh: float = CASCADE_DROP,
    oi_strict: bool = True,
    min_adv_usd: float = MIN_ADV_USD,
) -> list[int]:
    r_row = casc["ret_4h"][sig_ti, :]
    adv_row = casc["adv30"][sig_ti, :]
    oi_row = casc["oi_chg_4h"][sig_ti, :]
    vr_row = casc["vol_ratio_7d"][sig_ti, :]
    drop_mask = np.isfinite(r_row) & (r_row <= -drop_thresh) & np.isfinite(adv_row) & (adv_row >= min_adv_usd)
    if oi_strict:
        flush_mask = np.isfinite(oi_row) & (oi_row < -0.02) & np.isfinite(vr_row) & (vr_row > 2.0)
    else:
        flush_mask = (np.isfinite(oi_row) & (oi_row < -0.02)) | (np.isfinite(vr_row) & (vr_row > 2.5))
    cand_idx = np.where(drop_mask & flush_mask)[0]
    if len(cand_idx) == 0:
        return []
    return [int(i) for i in cand_idx[np.argsort(r_row[cand_idx])]]
