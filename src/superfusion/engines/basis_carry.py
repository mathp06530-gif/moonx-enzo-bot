"""BasisCarry_7D_DVOLGate_3x causal indicators and target weights."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from superfusion.constants import BASIS_DVOL_MAX, BASIS_RV_MAX, BASIS_TOP_K, DAY_MS, FOUR_H_MS, MIN_ADV_USD
from superfusion.data.market import MarketData


def _zscore_dict(items: list[tuple[int, float]]) -> dict[int, float]:
    if len(items) < 2:
        return {}
    vals = np.array([v for _, v in items], dtype=np.float64)
    mu = float(np.mean(vals))
    sd = float(np.std(vals, ddof=1))
    if sd <= 1e-12:
        return {}
    return {si: float(np.clip((v - mu) / sd, -3.0, 3.0)) for si, v in items}


def compute_dollar_neutral_invatr_weights(
    long_sis: list[int], short_sis: list[int], atrs: np.ndarray
) -> dict[int, float]:
    w_l = np.array([1.0 / max(float(atrs[si]), 0.01) for si in long_sis], dtype=np.float64)
    w_l = 0.5 * w_l / np.sum(w_l)
    w_s = np.array([1.0 / max(float(atrs[si]), 0.01) for si in short_sis], dtype=np.float64)
    w_s = 0.5 * w_s / np.sum(w_s)
    weights: dict[int, float] = {}
    for si, w in zip(long_sis, w_l, strict=True):
        weights[si] = float(w)
    for si, w in zip(short_sis, w_s, strict=True):
        weights[si] = -float(w)
    return weights


def build_basis_indicators(mkt: MarketData) -> dict:
    times = mkt.times
    n_t, n_s = mkt.close.shape
    high, low, close, fund = mkt.high, mkt.low, mkt.close, mkt.fund
    btc_si = mkt.sym_to_idx["BTCUSDT"] if "BTCUSDT" in mkt.sym_to_idx else 0

    dt_index = pd.to_datetime(times, unit="ms", utc=True)
    day_floor = dt_index.floor("D")
    unique_days = day_floor.unique().sort_values()
    day_to_di = {d: i for i, d in enumerate(unique_days)}
    n_d = len(unique_days)

    d_high = np.full((n_d, n_s), np.nan)
    d_low = np.full((n_d, n_s), np.nan)
    d_close = np.full((n_d, n_s), np.nan)
    bar_di = np.array([day_to_di[d] for d in day_floor], dtype=np.int32)
    is_day_close = ((times + FOUR_H_MS) % DAY_MS) == 0

    for di in range(n_d):
        idxs = np.where(bar_di == di)[0]
        if len(idxs) == 0:
            continue
        d_high[di] = np.nanmax(high[idxs], axis=0)
        d_low[di] = np.nanmin(low[idxs], axis=0)
        d_close[di] = close[idxs[-1]]

    prev_dc = np.vstack([np.full((1, n_s), np.nan), d_close[:-1]])
    tr = np.nanmax(
        np.stack([d_high - d_low, np.abs(d_high - prev_dc), np.abs(d_low - prev_dc)], axis=0),
        axis=0,
    )
    atr14_abs = pd.DataFrame(tr).rolling(14, min_periods=7).mean().values
    atr14_pct = atr14_abs / np.where(d_close > 0, d_close, np.nan)

    df_c4 = pd.DataFrame(close)
    btc_log_r = np.log(df_c4.iloc[:, btc_si] / df_c4.iloc[:, btc_si].shift(1))
    btc_rv_7d_ann = (btc_log_r.rolling(42, min_periods=18).std() * math.sqrt(6.0 * 365.0)).values

    prem_7d = pd.DataFrame(mkt.premium).rolling(42, min_periods=18).mean().values
    fund_7d = pd.DataFrame(fund).rolling(42, min_periods=12).sum().values

    if len(mkt.dvol_times) == 0:
        dvol_4h = np.full(n_t, np.nan)
    else:
        idx_dvol = np.searchsorted(mkt.dvol_times, times, side="right") - 1
        dvol_4h = np.where(idx_dvol >= 0, mkt.dvol_vals[np.maximum(idx_dvol, 0)], np.nan)

    return {
        "bar_di": bar_di,
        "is_day_close": is_day_close,
        "atr14_pct": atr14_pct,
        "btc_si": btc_si,
        "btc_rv_7d_ann": btc_rv_7d_ann,
        "dvol_4h": dvol_4h,
        "prem_7d": prem_7d,
        "fund_7d": fund_7d,
    }


def dvol_gate_ok(dvol: float, rv: float) -> bool:
    dv_ok = (not np.isfinite(dvol)) or (dvol <= BASIS_DVOL_MAX)
    rv_ok = (not np.isfinite(rv)) or (rv <= BASIS_RV_MAX)
    return bool(dv_ok and rv_ok)


def basis_target_weights(
    mkt: MarketData,
    ind: dict,
    ti: int,
    top_k: int = BASIS_TOP_K,
    min_adv_usd: float = MIN_ADV_USD,
) -> dict[int, float]:
    di = int(ind["bar_di"][ti])
    btc_si = int(ind["btc_si"])
    prem_items: list[tuple[int, float]] = []
    fund_items: list[tuple[int, float]] = []
    elig_sis: list[int] = []
    for si in range(mkt.n_s):
        if si == btc_si:
            continue
        if not (np.isfinite(mkt.adv30[ti, si]) and mkt.adv30[ti, si] >= min_adv_usd):
            continue
        px = mkt.close[ti, si]
        ap = ind["atr14_pct"][di, si]
        if not (np.isfinite(px) and np.isfinite(ap) and px > 0):
            continue
        p7 = ind["prem_7d"][ti, si]
        f7 = ind["fund_7d"][ti, si]
        if np.isfinite(p7) or np.isfinite(f7):
            elig_sis.append(si)
            if np.isfinite(p7):
                prem_items.append((si, float(p7)))
            if np.isfinite(f7):
                fund_items.append((si, float(f7)))
    zp = _zscore_dict(prem_items)
    zf = _zscore_dict(fund_items)
    scored: list[tuple[int, float]] = []
    for si in elig_sis:
        has_p, has_f = si in zp, si in zf
        if has_p and has_f:
            sc = -0.5 * zp[si] - 0.5 * zf[si]
        elif has_p:
            sc = -zp[si]
        elif has_f:
            sc = -zf[si]
        else:
            continue
        scored.append((si, sc))
    if len(scored) < 2 * top_k:
        return {}
    scored.sort(key=lambda x: x[1], reverse=True)
    long_sis = [x[0] for x in scored[:top_k]]
    short_sis = [x[0] for x in scored[-top_k:]]
    return compute_dollar_neutral_invatr_weights(long_sis, short_sis, ind["atr14_pct"][di])
