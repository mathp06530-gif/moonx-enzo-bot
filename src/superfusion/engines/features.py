"""Causal V4 40-feature pipeline on closed 4H bars."""

from __future__ import annotations

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS, FOUR_H_MS
from superfusion.data.market import MarketData

# Verified causal 40-feature set used by the V4/H75 3-model ensemble.
FEAT_14D_A = [
    "pct_ret_4h",
    "pct_ret_1d",
    "pct_ret_3d",
    "pct_ret_7d",
    "pct_ret_14d",
    "pct_ret_30d",
    "pct_mom_acc_3_7",
    "pct_mom_acc_7_30",
    "rv_1d",
    "rv_3d",
    "rv_7d",
    "rv_14d",
    "rv_30d",
    "rv_ratio_3_30",
    "rv_ratio_7_30",
    "range_1d",
    "range_7d",
    "pos_frac_7d",
    "pos_ch_14d",
    "pos_ch_30d",
    "z_ma30",
    "taker_imb_1d",
    "taker_imb_3d",
    "taker_imb_7d",
    "signed_vol_3d",
    "rel_vol_1_14",
    "rel_vol_7_30",
    "last_funding_rate",
    "cum_fund_1d",
    "prem_close",
    "oi_chg_1d",
    "btc_pct_ret_1d",
    "btc_pct_ret_7d",
    "btc_pct_ret_30d",
    "btc_rv_7d",
    "cs_rank_pct_ret_1d",
    "cs_rank_pct_ret_3d",
    "cs_rank_pct_ret_7d",
    "cs_rank_pct_ret_30d",
    "cs_rank_rv_7d",
]
FEATURE_COLS = FEAT_14D_A

BARS_1D = 6
BARS_3D = 18
BARS_7D = 42
BARS_14D = 84
BARS_30D = 180
PURGE_BARS = 85  # 14D + 1 bar


def _pct(close: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(close, np.nan, dtype=np.float64)
    prev = close[:-k]
    cur = close[k:]
    ok = np.isfinite(cur) & np.isfinite(prev) & (prev > 0.0)
    out[k:] = np.where(ok, cur / np.where(ok, prev, 1.0) - 1.0, np.nan)
    return out


def _log_returns(close: np.ndarray) -> np.ndarray:
    out = np.full_like(close, np.nan, dtype=np.float64)
    prev = close[:-1]
    cur = close[1:]
    ok = np.isfinite(cur) & np.isfinite(prev) & (prev > 0.0) & (cur > 0.0)
    out[1:] = np.where(ok, np.log(np.where(ok, cur / np.where(ok, prev, 1.0), 1.0)), np.nan)
    return out


def _rolling_std(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    min_periods = window if min_periods is None else min_periods
    return pd.DataFrame(values).rolling(window, min_periods=min_periods).std().to_numpy()


def _rolling_sum(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    min_periods = max(1, window // 2) if min_periods is None else min_periods
    return pd.DataFrame(values).rolling(window, min_periods=min_periods).sum().to_numpy()


def _rolling_mean(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    min_periods = max(1, window // 2) if min_periods is None else min_periods
    return pd.DataFrame(values).rolling(window, min_periods=min_periods).mean().to_numpy()


def _rolling_max(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    min_periods = max(1, window // 2) if min_periods is None else min_periods
    return pd.DataFrame(values).rolling(window, min_periods=min_periods).max().to_numpy()


def _rolling_min(values: np.ndarray, window: int, min_periods: int | None = None) -> np.ndarray:
    min_periods = max(1, window // 2) if min_periods is None else min_periods
    return pd.DataFrame(values).rolling(window, min_periods=min_periods).min().to_numpy()


def _safe_div(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    out = np.full_like(num, np.nan, dtype=np.float64)
    ok = np.isfinite(num) & np.isfinite(den) & (np.abs(den) > 1e-12)
    out[ok] = num[ok] / den[ok]
    return out


def _cs_rank(values: np.ndarray) -> np.ndarray:
    """Percentile rank across the universe on each bar. Ties use average rank."""
    n_t, n_s = values.shape
    out = np.full((n_t, n_s), np.nan, dtype=np.float64)
    for ti in range(n_t):
        row = values[ti]
        finite = np.isfinite(row)
        n = int(finite.sum())
        if n <= 0:
            continue
        ranks = pd.Series(row[finite]).rank(method="average", pct=True).to_numpy()
        out[ti, finite] = ranks
    return out


def _last_funding(fund: np.ndarray) -> np.ndarray:
    marked = np.where(fund != 0.0, fund, np.nan)
    filled = pd.DataFrame(marked).ffill().to_numpy()
    return np.where(np.isfinite(filled), filled, 0.0)


def _taker_arrays(mkt: MarketData) -> tuple[np.ndarray, np.ndarray]:
    n_t, n_s = mkt.close.shape
    taker = getattr(mkt, "taker_buy_qvol", None)
    if taker is None:
        nan = np.full((n_t, n_s), np.nan, dtype=np.float64)
        return nan, nan
    taker = np.asarray(taker, dtype=np.float64)
    qv = mkt.qvol
    imb = np.full((n_t, n_s), np.nan, dtype=np.float64)
    signed = np.full((n_t, n_s), np.nan, dtype=np.float64)
    ok = np.isfinite(taker) & np.isfinite(qv) & (qv > 0.0)
    # Imbalance in [-1, 1]: buy-initiated minus sell-initiated over total quote volume.
    imb[ok] = 2.0 * taker[ok] / qv[ok] - 1.0
    signed[ok] = 2.0 * taker[ok] - qv[ok]
    return imb, signed


def build_feature_frame(mkt: MarketData) -> pd.DataFrame:
    close = mkt.close
    high = mkt.high
    low = mkt.low
    n_t, n_s = close.shape
    btc_si = mkt.sym_to_idx.get("BTCUSDT", 0)

    pct_ret_4h = _pct(close, 1)
    pct_ret_1d = _pct(close, BARS_1D)
    pct_ret_3d = _pct(close, BARS_3D)
    pct_ret_7d = _pct(close, BARS_7D)
    pct_ret_14d = _pct(close, BARS_14D)
    pct_ret_30d = _pct(close, BARS_30D)
    pct_mom_acc_3_7 = pct_ret_3d - pct_ret_7d * (3.0 / 7.0)
    pct_mom_acc_7_30 = pct_ret_7d - pct_ret_30d * (7.0 / 30.0)

    logret = _log_returns(close)
    rv_1d = _rolling_std(logret, BARS_1D, min_periods=BARS_1D)
    rv_3d = _rolling_std(logret, BARS_3D, min_periods=max(6, BARS_3D // 2))
    rv_7d = _rolling_std(logret, BARS_7D, min_periods=max(12, BARS_7D // 2))
    rv_14d = _rolling_std(logret, BARS_14D, min_periods=max(24, BARS_14D // 2))
    rv_30d = _rolling_std(logret, BARS_30D, min_periods=max(40, BARS_30D // 2))
    rv_ratio_3_30 = _safe_div(rv_3d, rv_30d)
    rv_ratio_7_30 = _safe_div(rv_7d, rv_30d)

    hh_1d = _rolling_max(high, BARS_1D)
    ll_1d = _rolling_min(low, BARS_1D)
    hh_7d = _rolling_max(high, BARS_7D)
    ll_7d = _rolling_min(low, BARS_7D)
    range_1d = _safe_div(hh_1d - ll_1d, close)
    range_7d = _safe_div(hh_7d - ll_7d, close)

    pos_bar = np.where(np.isfinite(logret), (logret > 0.0).astype(np.float64), np.nan)
    pos_frac_7d = _rolling_mean(pos_bar, BARS_7D, min_periods=max(12, BARS_7D // 2))

    hh_14d = _rolling_max(high, BARS_14D)
    ll_14d = _rolling_min(low, BARS_14D)
    hh_30d = _rolling_max(high, BARS_30D)
    ll_30d = _rolling_min(low, BARS_30D)
    pos_ch_14d = _safe_div(close - ll_14d, hh_14d - ll_14d)
    pos_ch_30d = _safe_div(close - ll_30d, hh_30d - ll_30d)

    ma30 = _rolling_mean(close, BARS_30D, min_periods=max(40, BARS_30D // 2))
    sd30 = _rolling_std(close, BARS_30D, min_periods=max(40, BARS_30D // 2))
    z_ma30 = _safe_div(close - ma30, sd30)

    taker_imb, signed_vol = _taker_arrays(mkt)
    taker_imb_1d = _rolling_mean(taker_imb, BARS_1D, min_periods=BARS_1D)
    taker_imb_3d = _rolling_mean(taker_imb, BARS_3D, min_periods=max(6, BARS_3D // 2))
    taker_imb_7d = _rolling_mean(taker_imb, BARS_7D, min_periods=max(12, BARS_7D // 2))
    signed_vol_3d = _rolling_sum(signed_vol, BARS_3D, min_periods=max(6, BARS_3D // 2))

    qv_1d = _rolling_sum(mkt.qvol, BARS_1D)
    qv_7d = _rolling_sum(mkt.qvol, BARS_7D)
    qv_14d = _rolling_sum(mkt.qvol, BARS_14D)
    qv_30d = _rolling_sum(mkt.qvol, BARS_30D)
    rel_vol_1_14 = np.log((qv_1d + 1.0) / (qv_14d + 1.0))
    rel_vol_7_30 = np.log((qv_7d + 1.0) / (qv_30d + 1.0))
    rel_vol_1_14 = np.where(np.isfinite(qv_1d) & np.isfinite(qv_14d), rel_vol_1_14, np.nan)
    rel_vol_7_30 = np.where(np.isfinite(qv_7d) & np.isfinite(qv_30d), rel_vol_7_30, np.nan)

    last_funding_rate = _last_funding(mkt.fund)
    cum_fund_1d = _rolling_sum(mkt.fund, BARS_1D, min_periods=1)
    prem_close = mkt.premium

    oi = mkt.open_interest
    oi_chg_1d = np.full((n_t, n_s), np.nan, dtype=np.float64)
    oi_prev = oi[:-BARS_1D]
    oi_cur = oi[BARS_1D:]
    ok_oi = np.isfinite(oi_cur) & np.isfinite(oi_prev) & (oi_cur > 0.0) & (oi_prev > 0.0)
    oi_chg_1d[BARS_1D:] = np.where(ok_oi, np.log(np.where(ok_oi, oi_cur, 1.0)) - np.log(np.where(ok_oi, oi_prev, 1.0)), np.nan)

    btc_pct_ret_1d = np.repeat(pct_ret_1d[:, btc_si][:, None], n_s, axis=1)
    btc_pct_ret_7d = np.repeat(pct_ret_7d[:, btc_si][:, None], n_s, axis=1)
    btc_pct_ret_30d = np.repeat(pct_ret_30d[:, btc_si][:, None], n_s, axis=1)
    btc_rv_7d = np.repeat(rv_7d[:, btc_si][:, None], n_s, axis=1)

    cs_rank_pct_ret_1d = _cs_rank(pct_ret_1d)
    cs_rank_pct_ret_3d = _cs_rank(pct_ret_3d)
    cs_rank_pct_ret_7d = _cs_rank(pct_ret_7d)
    cs_rank_pct_ret_30d = _cs_rank(pct_ret_30d)
    cs_rank_rv_7d = _cs_rank(rv_7d)

    prev_c = np.vstack([np.full((1, n_s), np.nan), close[:-1, :]])
    tr = np.nanmax(
        np.stack([high - low, np.abs(high - prev_c), np.abs(low - prev_c)], axis=0),
        axis=0,
    )
    atr14 = pd.DataFrame(tr).rolling(BARS_14D, min_periods=24).mean().to_numpy()
    atr14_pct = np.where(np.isfinite(close) & (close > 0), atr14 / close, np.nan)

    arrays = {
        "pct_ret_4h": pct_ret_4h,
        "pct_ret_1d": pct_ret_1d,
        "pct_ret_3d": pct_ret_3d,
        "pct_ret_7d": pct_ret_7d,
        "pct_ret_14d": pct_ret_14d,
        "pct_ret_30d": pct_ret_30d,
        "pct_mom_acc_3_7": pct_mom_acc_3_7,
        "pct_mom_acc_7_30": pct_mom_acc_7_30,
        "rv_1d": rv_1d,
        "rv_3d": rv_3d,
        "rv_7d": rv_7d,
        "rv_14d": rv_14d,
        "rv_30d": rv_30d,
        "rv_ratio_3_30": rv_ratio_3_30,
        "rv_ratio_7_30": rv_ratio_7_30,
        "range_1d": range_1d,
        "range_7d": range_7d,
        "pos_frac_7d": pos_frac_7d,
        "pos_ch_14d": pos_ch_14d,
        "pos_ch_30d": pos_ch_30d,
        "z_ma30": z_ma30,
        "taker_imb_1d": taker_imb_1d,
        "taker_imb_3d": taker_imb_3d,
        "taker_imb_7d": taker_imb_7d,
        "signed_vol_3d": signed_vol_3d,
        "rel_vol_1_14": rel_vol_1_14,
        "rel_vol_7_30": rel_vol_7_30,
        "last_funding_rate": last_funding_rate,
        "cum_fund_1d": cum_fund_1d,
        "prem_close": prem_close,
        "oi_chg_1d": oi_chg_1d,
        "btc_pct_ret_1d": btc_pct_ret_1d,
        "btc_pct_ret_7d": btc_pct_ret_7d,
        "btc_pct_ret_30d": btc_pct_ret_30d,
        "btc_rv_7d": btc_rv_7d,
        "cs_rank_pct_ret_1d": cs_rank_pct_ret_1d,
        "cs_rank_pct_ret_3d": cs_rank_pct_ret_3d,
        "cs_rank_pct_ret_7d": cs_rank_pct_ret_7d,
        "cs_rank_pct_ret_30d": cs_rank_pct_ret_30d,
        "cs_rank_rv_7d": cs_rank_rv_7d,
    }

    rows: dict[str, list] = {
        "open_time": [],
        "symbol": [],
        "si": [],
        "close": [],
        "atr14_pct": [],
        "adv_30d": [],
        "fwd_14d": [],
        "fwd_ret_14D": [],
    }
    for col in FEAT_14D_A:
        rows[col] = []

    for ti in range(n_t):
        t_ms = int(mkt.times[ti])
        for si, sym in enumerate(mkt.symbols):
            if not np.isfinite(close[ti, si]):
                continue
            rows["open_time"].append(t_ms)
            rows["symbol"].append(sym)
            rows["si"].append(si)
            rows["close"].append(float(close[ti, si]))
            rows["atr14_pct"].append(float(atr14_pct[ti, si]) if np.isfinite(atr14_pct[ti, si]) else np.nan)
            rows["adv_30d"].append(float(mkt.adv30[ti, si]) if np.isfinite(mkt.adv30[ti, si]) else np.nan)
            fwd = (
                float(close[ti + BARS_14D, si] / close[ti, si] - 1.0)
                if ti + BARS_14D < n_t and np.isfinite(close[ti + BARS_14D, si]) and close[ti, si] > 0
                else np.nan
            )
            rows["fwd_14d"].append(fwd)
            rows["fwd_ret_14D"].append(fwd)
            for col in FEAT_14D_A:
                val = arrays[col][ti, si]
                rows[col].append(float(val) if np.isfinite(val) else np.nan)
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
