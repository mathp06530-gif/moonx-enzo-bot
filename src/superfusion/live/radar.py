"""Causal Top-2% ML radar for the 4H PAPER TRADING live feed."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from superfusion.constants import FOUR_H_MS
from superfusion.data.market import MarketData
from superfusion.engines.v4_sniper import (
    MODEL_MODE_ML,
    add_causal_top2_thresholds,
    causal_top2_past_scores,
    fit_v4_predictions,
)

TOP2_RADAR_ENGINE = "V4/H75 Top-2% ML Ensemble (FEAT_14D_A)"
TOP2_REQUIRED_PERCENTILE = 98.0
TOP2_CANDIDATE_LIMIT = 8
TOP2_LOG_LIMIT = 5


def json_safe(value: Any) -> Any:
    """Replace NaN/Inf with None so json.dumps(..., allow_nan=False) succeeds."""
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def _finite_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round_or_none(value: Any, digits: int) -> float | None:
    number = _finite_float(value)
    if number is None:
        return None
    return round(number, digits)


def _percentile_180d(score: float, past_scores: np.ndarray) -> float:
    finite = past_scores[np.isfinite(past_scores)] if past_scores.size else past_scores
    if finite.size == 0 or not math.isfinite(score):
        return 0.0
    return round(100.0 * float(np.mean(finite <= score)), 2)


def _side_from_dir(direction: Any) -> str:
    try:
        return "LONG" if int(direction) == 1 else "SHORT"
    except (TypeError, ValueError):
        return "SHORT"


def last_closed_prices(mkt: MarketData) -> dict[str, float | None]:
    prices: dict[str, float | None] = {}
    ti = mkt.last_closed_index()
    for symbol, si in mkt.sym_to_idx.items():
        prices[str(symbol)] = _finite_float(mkt.close[ti, si])
    return prices


def build_top2_radar(
    ranked: pd.DataFrame,
    *,
    bar_close_utc: str,
    last_open_ms: int,
    prices: dict[str, float | None] | None = None,
    past_scores: np.ndarray | None = None,
    model_mode: str = MODEL_MODE_ML,
    is_trained: bool = True,
    model_cutoff_utc: str | None = None,
) -> dict[str, Any]:
    """Build the public top2_radar object from already-ranked live V4 scores."""
    entry_open_ms = int(last_open_ms) + FOUR_H_MS
    bar = ranked.loc[ranked["entry_open_ms"].astype(np.int64) == entry_open_ms].copy()
    if past_scores is None:
        past_scores = causal_top2_past_scores(ranked, entry_open_ms)
    past_scores = np.asarray(past_scores, dtype=np.float64)
    prices = prices or {}

    tau_raw = None
    if not bar.empty and "tau_top2" in bar.columns:
        tau_raw = _finite_float(bar["tau_top2"].iloc[0])
    tau_top2 = _round_or_none(tau_raw, 6)

    scored_rows: list[dict[str, Any]] = []
    triggered_count = 0
    for row in bar.itertuples(index=False):
        score_raw = _finite_float(row.conf)
        if score_raw is None:
            continue
        triggered = bool(row.pass_top2)
        if triggered:
            triggered_count += 1
        score = round(score_raw, 6)
        gap = None if tau_top2 is None else round(score - tau_top2, 6)
        symbol = str(row.symbol)
        scored_rows.append(
            {
                "symbol": symbol,
                "score": score,
                "tau_top2": tau_top2,
                "gap_to_tau": gap,
                "percentile_180d": _percentile_180d(score_raw, past_scores),
                "triggered": triggered,
                "side": _side_from_dir(row.dir),
                "price": _round_or_none(prices.get(symbol), 8),
            }
        )

    scored_rows.sort(key=lambda item: (-float(item["score"]), str(item["symbol"])))
    top_candidates = []
    for rank, item in enumerate(scored_rows[:TOP2_CANDIDATE_LIMIT], start=1):
        top_candidates.append({"rank": rank, **item})

    radar = {
        "bar_close_utc": bar_close_utc,
        "engine": TOP2_RADAR_ENGINE,
        "tau_top2": tau_top2,
        "required_percentile": TOP2_REQUIRED_PERCENTILE,
        "universe_scored": len(scored_rows),
        "triggered_count": triggered_count,
        "top_candidates": top_candidates,
        "model_mode": model_mode,
        "is_trained": bool(is_trained),
        "model_cutoff_utc": model_cutoff_utc,
    }
    return json_safe(radar)


def _cutoff_utc(cutoff_ms: int | None) -> str | None:
    if cutoff_ms is None:
        return None
    return datetime.fromtimestamp(int(cutoff_ms) / 1000.0, tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compute_live_top2_radar(
    mkt: MarketData,
    *,
    bar_close_utc: str,
    cache_dir: str | Path | None = None,
    train_if_missing: bool = True,
    model_path: str | Path | None = None,
    persist_paths: list[str | Path] | None = None,
) -> dict[str, Any]:
    """Score the latest closed 4H bar with the live V4 ensemble and causal tau_top2."""
    pred, _features, _regime, predictor = fit_v4_predictions(
        mkt,
        train_if_missing=train_if_missing,
        cache_dir=cache_dir,
        model_path=model_path,
        persist_paths=persist_paths,
    )
    if not predictor.is_trained:
        raise RuntimeError("Live Top-2 radar requires a trained V4 LogReg+Ridge+LightGBM ensemble")
    ranked = add_causal_top2_thresholds(pred, v7_parity=True)
    last_open_ms = int(mkt.times[-1])
    entry_open_ms = last_open_ms + FOUR_H_MS
    past_scores = causal_top2_past_scores(pred, entry_open_ms)
    return build_top2_radar(
        ranked,
        bar_close_utc=bar_close_utc,
        last_open_ms=last_open_ms,
        prices=last_closed_prices(mkt),
        past_scores=past_scores,
        model_mode=MODEL_MODE_ML,
        is_trained=True,
        model_cutoff_utc=_cutoff_utc(predictor.cutoff_ms),
    )


def preserve_top2_radar(
    prior_radar: Any,
    *,
    last_bar_utc: str,
    processed_new_bar: bool,
) -> dict[str, Any] | None:
    if processed_new_bar or not isinstance(prior_radar, dict):
        return None
    if prior_radar.get("bar_close_utc") != last_bar_utc:
        return None
    if not isinstance(prior_radar.get("top_candidates"), list):
        return None
    if prior_radar.get("model_mode") != MODEL_MODE_ML or prior_radar.get("is_trained") is not True:
        return None
    return json_safe(prior_radar)


def format_top2_radar_summary(radar: dict[str, Any] | None) -> str:
    if not isinstance(radar, dict):
        return "TOP-2% ML RADAR | unavailable"
    tau = radar.get("tau_top2")
    tau_txt = "n/a" if tau is None else f"{float(tau):.6f}"
    triggered = int(radar.get("triggered_count") or 0)
    universe = int(radar.get("universe_scored") or 0)
    lines = [
        f"TOP-2% ML RADAR | {radar.get('engine', TOP2_RADAR_ENGINE)}",
        (
            f"bar_close_utc={radar.get('bar_close_utc')} tau_top2={tau_txt} "
            f"triggered={triggered}/{universe} model_mode={radar.get('model_mode')} "
            f"is_trained={radar.get('is_trained')}"
        ),
    ]
    candidates = list(radar.get("top_candidates") or [])[:TOP2_LOG_LIMIT]
    for item in candidates:
        score = item.get("score")
        pct = item.get("percentile_180d")
        gap = item.get("gap_to_tau")
        score_txt = "n/a" if score is None else f"{float(score):.6f}"
        pct_txt = "n/a" if pct is None else f"{float(pct):.2f}"
        gap_txt = "n/a" if gap is None else f"{float(gap):+.6f}"
        lines.append(
            f"  {int(item.get('rank') or 0)}. {item.get('symbol')} "
            f"score={score_txt} percentile_180d={pct_txt} "
            f"gap_to_tau={gap_txt} triggered={bool(item.get('triggered'))}"
        )
    return "\n".join(lines)
