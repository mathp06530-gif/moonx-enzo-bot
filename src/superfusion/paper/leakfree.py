"""Leak-free causal helpers: PA idle-cash lag-1 and previous-bar quote volume."""

from __future__ import annotations

import numpy as np
import pandas as pd

from superfusion.data.market import MarketData


def lag_pa_map(pa_map: dict[str, float] | None) -> dict[str, float]:
    """Credit day D with the portable-alpha return of day D-1."""
    if not pa_map:
        return {}
    out: dict[str, float] = {}
    for day, _value in pa_map.items():
        prev = (pd.Timestamp(day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        out[str(day)] = float(pa_map.get(prev, 0.0))
    return out


def qvol_lag1(mkt: MarketData) -> np.ndarray:
    lagged = getattr(mkt, "qvol_lag1", None)
    if lagged is not None:
        return lagged
    out = np.full_like(mkt.qvol, np.nan)
    if mkt.n_t > 1:
        out[1:] = mkt.qvol[:-1]
    return out


def causal_conv_mult(seen_scores: list[float], score: float) -> float:
    """Strictly causal linear conviction sizing from 0.65x to 1.50x."""
    if len(seen_scores) < 20 or not np.isfinite(score):
        return 1.0
    arr = np.asarray(seen_scores, dtype=np.float64)
    pct = float(np.mean(arr <= score))
    return 0.65 + 0.85 * pct
