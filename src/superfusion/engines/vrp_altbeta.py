"""Causal VRP_AltBeta_Short_3x indicators and candidate selection."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from superfusion.constants import MIN_ADV_USD, VRP_BETA_BARS, VRP_RV_BARS, VRP_TOP_K
from superfusion.data.market import MarketData


def _align_dvol(mkt: MarketData) -> np.ndarray:
    n_t = mkt.n_t
    if len(mkt.dvol_times) == 0:
        return np.full(n_t, np.nan, dtype=np.float64)
    idx = np.searchsorted(mkt.dvol_times, mkt.times, side="right") - 1
    return np.where(idx >= 0, mkt.dvol_vals[np.maximum(idx, 0)], np.nan)


def build_vrp_arrays(mkt: MarketData) -> dict[str, np.ndarray]:
    close = mkt.close
    n_t, n_s = close.shape
    btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)
    btc = close[:, btc_si]
    r_btc = np.full(n_t, np.nan, dtype=np.float64)
    ok = np.isfinite(btc[1:]) & np.isfinite(btc[:-1]) & (btc[:-1] > 0) & (btc[1:] > 0)
    r_btc[1:] = np.where(ok, np.log(btc[1:] / btc[:-1]), np.nan)

    rv = np.full(n_t, np.nan, dtype=np.float64)
    for i in range(n_t):
        start = i - (VRP_RV_BARS - 1)
        if start < 1:
            continue
        window = r_btc[start : i + 1]
        if np.isfinite(window).sum() < VRP_RV_BARS:
            continue
        rv[i] = float(np.std(window, ddof=1) * math.sqrt(2190.0) * 100.0)

    dvol = _align_dvol(mkt)
    vrp = dvol - rv

    btc_ret_72h = np.full(n_t, np.nan, dtype=np.float64)
    btc_ret_72h[18:] = np.where(
        np.isfinite(btc[18:]) & np.isfinite(btc[:-18]) & (btc[:-18] > 0),
        btc[18:] / btc[:-18] - 1.0,
        np.nan,
    )

    df_c = pd.DataFrame(close)
    ret4 = df_c.pct_change(fill_method=None)
    btc_r4 = ret4.iloc[:, btc_si]
    var_btc = btc_r4.rolling(VRP_BETA_BARS, min_periods=60).var()
    beta = np.full((n_t, n_s), np.nan, dtype=np.float64)
    beta[:, btc_si] = 1.0
    for si in range(n_s):
        if si == btc_si:
            continue
        cov = ret4.iloc[:, si].rolling(VRP_BETA_BARS, min_periods=60).cov(btc_r4)
        beta[:, si] = (cov / var_btc.replace(0.0, np.nan)).clip(-0.5, 3.0).to_numpy()

    prev_c = np.vstack([np.full((1, n_s), np.nan), close[:-1, :]])
    tr = np.nanmax(
        np.stack([mkt.high - mkt.low, np.abs(mkt.high - prev_c), np.abs(mkt.low - prev_c)], axis=0),
        axis=0,
    )
    atr = pd.DataFrame(tr).rolling(84, min_periods=24).mean().to_numpy(dtype=np.float64)
    atr_pct = np.where(np.isfinite(close) & (close > 0.0), atr / close, np.nan)

    return {
        "r_btc": r_btc,
        "rv_14d_ann": rv,
        "dvol": dvol,
        "vrp_14d": vrp,
        "btc_ret_72h": btc_ret_72h,
        "beta_30d": beta,
        "atr_pct": atr_pct,
        "btc_si": np.array([btc_si]),
    }


def vrp_entry_ok(vrp: dict[str, np.ndarray], sig_ti: int) -> bool:
    if sig_ti < 0:
        return False
    vrp_v = float(vrp["vrp_14d"][sig_ti])
    ret_v = float(vrp["btc_ret_72h"][sig_ti])
    return bool(np.isfinite(vrp_v) and np.isfinite(ret_v) and vrp_v > 0.0 and ret_v < 0.0)


def vrp_short_candidates(
    mkt: MarketData,
    vrp: dict[str, np.ndarray],
    sig_ti: int,
    top_k: int = VRP_TOP_K,
    min_adv_usd: float = MIN_ADV_USD,
) -> list[int]:
    if not vrp_entry_ok(vrp, sig_ti):
        return []
    btc_si = int(vrp["btc_si"][0])
    scored: list[tuple[int, float]] = []
    for si in range(mkt.n_s):
        if si == btc_si:
            continue
        adv = mkt.adv30[sig_ti, si]
        beta = vrp["beta_30d"][sig_ti, si]
        px = mkt.close[sig_ti, si]
        if not (np.isfinite(adv) and adv >= min_adv_usd and np.isfinite(beta) and np.isfinite(px) and px > 0):
            continue
        scored.append((si, float(beta)))
    scored.sort(key=lambda x: x[1], reverse=True)
    return [si for si, _ in scored[:top_k]]
