"""Strict schema checks for the public paper_live_state.json feed."""

from __future__ import annotations

from typing import Any

REQUIRED_TOP = (
    "schema_version",
    "paper_only",
    "updated_at_utc",
    "last_bar_utc",
    "created_utc",
    "recent_4h_events",
    "profiles",
)
REQUIRED_PROFILE = (
    "label",
    "initial_capital_eur",
    "current_balance_eur",
    "cumulative_gain_pct",
    "current_drawdown_pct",
    "max_drawdown_pct",
    "total_trades",
    "open_positions_count",
    "liquidations",
    "equity_curve",
    "open_positions",
    "closed_trades",
)
LIVE_PROFILE_KEYS = (
    "SF5_Asym_V4_5x_Casc_45x_VRP_45x",
    "SF5_45V4_25Casc_15BC_15VRP_L150",
    "SF5_45H75_25Casc_15BC_15VRP",
)


def validate_paper_live_state(payload: dict[str, Any]) -> None:
    missing = [k for k in REQUIRED_TOP if k not in payload]
    if missing:
        raise ValueError(f"paper_live_state missing keys: {missing}")
    if payload["schema_version"] != 1:
        raise ValueError("schema_version must be 1")
    if payload["paper_only"] is not True:
        raise ValueError("paper_only must be true")
    if not isinstance(payload["recent_4h_events"], list):
        raise ValueError("recent_4h_events must be a list")
    profiles = payload["profiles"]
    if not isinstance(profiles, dict):
        raise ValueError("profiles must be an object")
    for key in LIVE_PROFILE_KEYS:
        if key not in profiles:
            raise ValueError(f"missing profile {key}")
        block = profiles[key]
        miss = [k for k in REQUIRED_PROFILE if k not in block]
        if miss:
            raise ValueError(f"{key} missing keys: {miss}")
        if float(block["initial_capital_eur"]) != 246.0:
            raise ValueError(f"{key} initial_capital_eur must be 246.0")
        if int(block["open_positions_count"]) != len(block.get("open_positions") or []):
            raise ValueError(f"{key} open_positions_count must match open_positions")
        if not isinstance(block["equity_curve"], list) or not block["equity_curve"]:
            raise ValueError(f"{key} equity_curve must be a non-empty list")
        point = block["equity_curve"][0]
        if "bar_close_utc" not in point or "equity_eur" not in point:
            raise ValueError(f"{key} equity_curve points need bar_close_utc and equity_eur")
