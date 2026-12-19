"""PAPER TRADING performance metrics."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def max_drawdown(equity: np.ndarray, init_cap: float) -> float:
    if len(equity) == 0:
        return 0.0
    peak = np.maximum.accumulate(np.concatenate([[init_cap], equity]))[1:]
    dd = equity / np.maximum(peak, 1e-12) - 1.0
    return float(np.min(dd))


def monthly_returns(dates: list, equity: list[float] | np.ndarray, init_cap: float) -> list[tuple[str, float]]:
    if len(dates) == 0:
        return []
    s = pd.Series(np.asarray(equity, dtype=float), index=pd.DatetimeIndex(dates))
    s_m = s.resample("ME").last().dropna()
    out = []
    prev = float(init_cap)
    for dt, val in s_m.items():
        v = float(val)
        r = (v / prev - 1.0) * 100.0 if prev > 0 else 0.0
        out.append((dt.strftime("%Y-%m"), r))
        prev = v
    return out


def summarize_paper_state(state: dict[str, Any]) -> dict[str, Any]:
    init_cap = float(state.get("initial_capital", 0.0))
    hist = state.get("equity_history") or []
    equity = np.array([float(x["equity"]) for x in hist], dtype=float) if hist else np.array([], dtype=float)
    dates = [pd.Timestamp(x["ts"], tz="UTC") if not isinstance(x["ts"], pd.Timestamp) else x["ts"] for x in hist]
    trades = state.get("closed_trades") or []
    n_liq = sum(1 for t in trades if t.get("exit_reason") == "LIQ")
    realized = sum(float(t.get("net_pnl", 0.0)) for t in trades)
    last_eq = float(equity[-1]) if len(equity) else init_cap
    mrets = monthly_returns(dates, equity, init_cap) if len(equity) else []
    green = sum(1 for _, v in mrets if v > 0)
    return {
        "mode": "PAPER TRADING",
        "profile": state.get("profile"),
        "initial_capital": init_cap,
        "equity": last_eq,
        "realized_pnl": realized,
        "unrealized_pnl": last_eq - init_cap - realized,
        "max_drawdown": max_drawdown(equity, init_cap) if len(equity) else 0.0,
        "n_liq": n_liq,
        "n_trades": len(trades),
        "green_months": green,
        "n_months": len(mrets),
        "monthly_returns": mrets,
        "open_positions": state.get("open_positions") or [],
        "last_bar_ms": state.get("last_bar_ms"),
    }
