#!/usr/bin/env python3
"""Closed-bar 7-day parity replay for the leak-free V7 champion."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from superfusion.config import AppConfig  # noqa: E402
from superfusion.constants import (  # noqa: E402
    FEE_RT_1X,
    FOUR_H_MS,
    H75_SL_SCALE,
    LIVE_CAPITAL_EUR,
    LIVE_PROFILE,
    NL_SL_SCALE,
    PAPER_ONLY,
    STRATEGY_VERSION,
)
from superfusion.data.market import load_market_data  # noqa: E402
from superfusion.engines.v4_sniper import add_causal_top2_thresholds, fit_v4_predictions  # noqa: E402
from superfusion.paper.portfolio import build_portfolio_from_config  # noqa: E402
from superfusion.profiles import v7_champion_weights  # noqa: E402
from superfusion.safety import assert_paper_only  # noqa: E402
from superfusion.universe import UNIVERSE_40, UNIVERSE_SIZE  # noqa: E402

REPLAY_BARS = 42  # 7 days of closed 4H bars


def _cfg(cache_dir: Path, model_path: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.profile = LIVE_PROFILE
    cfg.capital_eur = LIVE_CAPITAL_EUR
    cfg.cache_dir = cache_dir
    cfg.model_path = model_path
    cfg.train_if_missing = True
    cfg.fixture_mode = True
    cfg.validate()
    return cfg


def run_replay(cache_dir: Path, fixture_mode: bool, out_path: Path | None = None) -> dict:
    assert_paper_only()
    if PAPER_ONLY is not True:
        raise RuntimeError("PAPER_ONLY lock failed")
    mkt = load_market_data(
        cache_dir,
        symbols=list(UNIVERSE_40),
        fixture_mode=fixture_mode,
        refresh=not fixture_mode,
    )
    if mkt.n_s != UNIVERSE_SIZE:
        raise RuntimeError(f"Parity replay requires {UNIVERSE_SIZE} V7 symbols, got {mkt.n_s}")
    if mkt.n_t < REPLAY_BARS + 90:
        raise RuntimeError("Parity replay needs more than 7 days of closed 4H history")

    model_path = cache_dir / "v4_ensemble.joblib"
    pred, _features, _regime, predictor = fit_v4_predictions(
        mkt,
        model_path=model_path,
        train_if_missing=True,
        cache_dir=cache_dir,
    )
    if not predictor.is_trained:
        raise RuntimeError("Parity replay refused an untrained ensemble")
    ranked = add_causal_top2_thresholds(pred, v7_parity=True)
    last_entry = int(mkt.times[-1]) + FOUR_H_MS
    last_tau = ranked.loc[ranked["entry_open_ms"] == last_entry, "tau_top2"]
    tau = None if last_tau.empty else float(last_tau.iloc[0])

    cfg = _cfg(cache_dir, model_path)
    port_a = build_portfolio_from_config(mkt, cfg)
    port_b = build_portfolio_from_config(mkt, cfg)
    start = mkt.n_t - REPLAY_BARS
    port_a.last_bar_ms = int(mkt.times[start - 1])
    port_b.last_bar_ms = int(mkt.times[start - 1])
    eq_a = []
    eq_b = []
    for ti in range(start, mkt.n_t):
        eq_a.append(port_a.step_bar(ti, is_last_bar=(ti == mkt.n_t - 1)))
        eq_b.append(port_b.step_bar(ti, is_last_bar=(ti == mkt.n_t - 1)))

    if port_a.sleeves["H75"].sl_scale != H75_SL_SCALE:
        raise RuntimeError("H75 SL multiplier drifted from 1.6")
    expected_nl = min(0.25, 0.78 / (2.0 * 1.25)) * NL_SL_SCALE
    if abs(port_a.sleeves["NL"].sl_pct - expected_nl) > 1e-12:
        raise RuntimeError("NL SL multiplier drifted from 0.8")
    if port_a.fee_rt != FEE_RT_1X:
        raise RuntimeError("Replay fee_rt is not 0.14% round-trip")
    if eq_a != eq_b:
        raise RuntimeError("Independent V7 replays diverged")
    if any(not (e == e) or e <= 0 for e in eq_a):
        raise RuntimeError("Replay produced a non-finite or non-positive equity")

    summary = {
        "strategy_version": STRATEGY_VERSION,
        "paper_only": True,
        "universe_size": UNIVERSE_SIZE,
        "replay_bars": REPLAY_BARS,
        "tau_top2": tau,
        "h75_sl_scale": H75_SL_SCALE,
        "nl_sl_scale": NL_SL_SCALE,
        "fee_rt": FEE_RT_1X,
        "weights": v7_champion_weights(),
        "start_equity": LIVE_CAPITAL_EUR,
        "end_equity": float(eq_a[-1]),
        "n_trades": len(port_a.closed_trades),
        "model_trained": True,
        "match": True,
    }
    if out_path is not None:
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="V7 7-day closed-bar parity replay")
    parser.add_argument("--cache-dir", default="data/cache")
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    run_replay(Path(args.cache_dir), fixture_mode=args.fixture, out_path=Path(args.out) if args.out else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
