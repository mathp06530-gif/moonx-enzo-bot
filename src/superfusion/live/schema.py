"""Strict schema checks for the public paper_live_state.json feed."""

from __future__ import annotations

import math
from typing import Any

from superfusion.constants import LIVE_CAPITAL_EUR, LIVE_PROFILE, STRATEGY_VERSION
from superfusion.engines.v4_sniper import MODEL_MODE_ML
from superfusion.universe import UNIVERSE_SIZE, V7_ACTIVE_UNIVERSE_SIZE, V7_DELISTED_SYMBOLS

REQUIRED_TOP = (
    "schema_version",
    "paper_only",
    "updated_at_utc",
    "last_bar_utc",
    "created_utc",
    "recent_4h_events",
    "profiles",
    "top2_radar",
)
REQUIRED_PROVENANCE = (
    "strategy_version",
    "model_mode",
    "is_trained",
    "model_version",
    "trained_until_utc",
    "tau",
    "universe_size",
    "weights",
)
REQUIRED_RADAR = (
    "bar_close_utc",
    "engine",
    "tau_top2",
    "required_percentile",
    "universe_scored",
    "triggered_count",
    "top_candidates",
)
REQUIRED_CANDIDATE = (
    "rank",
    "symbol",
    "score",
    "tau_top2",
    "gap_to_tau",
    "percentile_180d",
    "triggered",
    "side",
    "price",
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
LIVE_PROFILE_KEYS = (LIVE_PROFILE,)
# Legacy SF5 keys remain accepted so dashboards that still look them up keep working
# when a feed also publishes the V7 champion under those aliases.
LEGACY_SF5_PROFILE_KEYS = (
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
        _validate_profile_block(key, profiles[key])
    for key in LEGACY_SF5_PROFILE_KEYS:
        if key in profiles:
            _validate_profile_block(key, profiles[key])
    _validate_top2_radar(payload.get("top2_radar"), payload.get("last_bar_utc"))
    _validate_provenance(payload)


def _validate_profile_block(key: str, block: Any) -> None:
    if not isinstance(block, dict):
        raise ValueError(f"{key} must be an object")
    miss = [k for k in REQUIRED_PROFILE if k not in block]
    if miss:
        raise ValueError(f"{key} missing keys: {miss}")
    if float(block["initial_capital_eur"]) != float(LIVE_CAPITAL_EUR):
        raise ValueError(f"{key} initial_capital_eur must be {LIVE_CAPITAL_EUR}")
    if int(block["open_positions_count"]) != len(block.get("open_positions") or []):
        raise ValueError(f"{key} open_positions_count must match open_positions")
    if not isinstance(block["equity_curve"], list) or not block["equity_curve"]:
        raise ValueError(f"{key} equity_curve must be a non-empty list")
    point = block["equity_curve"][0]
    if "bar_close_utc" not in point or "equity_eur" not in point:
        raise ValueError(f"{key} equity_curve points need bar_close_utc and equity_eur")


def _validate_provenance(payload: dict[str, Any]) -> None:
    missing = [k for k in REQUIRED_PROVENANCE if k not in payload]
    if missing:
        raise ValueError(f"paper_live_state missing provenance keys: {missing}")
    if payload["strategy_version"] != STRATEGY_VERSION:
        raise ValueError(f"strategy_version must be {STRATEGY_VERSION}")
    if payload["model_mode"] != MODEL_MODE_ML:
        raise ValueError("model_mode must be ml_ensemble")
    if payload["is_trained"] is not True:
        raise ValueError("is_trained must be true")
    if not payload.get("model_version"):
        raise ValueError("model_version/hash is required")
    universe_size = int(payload["universe_size"])
    # 40 remains accepted so previously published paper_live_state.json feeds still validate.
    if universe_size not in {int(V7_ACTIVE_UNIVERSE_SIZE), int(UNIVERSE_SIZE)}:
        raise ValueError(
            f"universe_size must be {V7_ACTIVE_UNIVERSE_SIZE} "
            f"(or legacy {UNIVERSE_SIZE}), got {universe_size}"
        )
    delisted = payload.get("delisted_symbols")
    if delisted is not None:
        if not isinstance(delisted, list) or sorted(str(x) for x in delisted) != sorted(V7_DELISTED_SYMBOLS):
            raise ValueError(f"delisted_symbols must be {sorted(V7_DELISTED_SYMBOLS)}")
    if not _finite_or_none(payload.get("tau")):
        raise ValueError("tau must be finite or null")
    weights = payload["weights"]
    if not isinstance(weights, dict) or not weights:
        raise ValueError("weights must be a non-empty object")
    if abs(sum(float(v) for v in weights.values()) - 1.0) > 1e-6:
        raise ValueError("weights must sum to 1")


def _finite_or_none(value: Any) -> bool:
    if value is None:
        return True
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _validate_top2_radar(radar: Any, last_bar_utc: Any) -> None:
    if not isinstance(radar, dict):
        raise ValueError("top2_radar must be an object")
    missing = [k for k in REQUIRED_RADAR if k not in radar]
    if missing:
        raise ValueError(f"top2_radar missing keys: {missing}")
    if radar.get("bar_close_utc") != last_bar_utc:
        raise ValueError("top2_radar.bar_close_utc must match last_bar_utc")
    if float(radar["required_percentile"]) != 98.0:
        raise ValueError("top2_radar.required_percentile must be 98.0")
    if radar.get("model_mode") != MODEL_MODE_ML:
        raise ValueError("top2_radar.model_mode must be ml_ensemble")
    if radar.get("is_trained") is not True:
        raise ValueError("top2_radar.is_trained must be true")
    if not _finite_or_none(radar.get("tau_top2")):
        raise ValueError("top2_radar.tau_top2 must be finite or null")
    candidates = radar["top_candidates"]
    if not isinstance(candidates, list):
        raise ValueError("top2_radar.top_candidates must be a list")
    prev_score = None
    for idx, item in enumerate(candidates, start=1):
        if not isinstance(item, dict):
            raise ValueError("top2_radar candidates must be objects")
        miss = [k for k in REQUIRED_CANDIDATE if k not in item]
        if miss:
            raise ValueError(f"top2_radar candidate missing keys: {miss}")
        if int(item["rank"]) != idx:
            raise ValueError("top2_radar ranks must be 1..N in score order")
        if item.get("side") not in {"LONG", "SHORT"}:
            raise ValueError("top2_radar candidate side must be LONG or SHORT")
        for field in ("score", "tau_top2", "gap_to_tau", "percentile_180d", "price"):
            if not _finite_or_none(item.get(field)):
                raise ValueError(f"top2_radar candidate {field} must be finite or null")
        score = item.get("score")
        if score is not None and prev_score is not None and float(score) > float(prev_score) + 1e-12:
            raise ValueError("top2_radar.top_candidates must be sorted by score descending")
        if score is not None:
            prev_score = score
    if int(radar["triggered_count"]) < 0 or int(radar["universe_scored"]) < 0:
        raise ValueError("top2_radar counts must be non-negative")
    if int(radar["triggered_count"]) > int(radar["universe_scored"]):
        raise ValueError("top2_radar.triggered_count cannot exceed universe_scored")
