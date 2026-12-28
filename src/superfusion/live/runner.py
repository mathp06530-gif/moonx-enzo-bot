"""Idempotent 4H PAPER TRADING runner for the leak-free V7 champion."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from superfusion.config import AppConfig
from superfusion.constants import (
    FOUR_H_MS,
    H75_SL_SCALE,
    LIVE_CAPITAL_EUR,
    LIVE_PROFILE,
    NL_SL_SCALE,
    PAPER_ONLY,
    PAPER_TRADING_LABEL,
    STRATEGY_VERSION,
)
from superfusion.data.market import load_market_data
from superfusion.engines.v4_sniper import MODEL_MODE_ML, STABLE_ENSEMBLE_NAME, V4Predictor
from superfusion.live.bars import assert_last_bar_matches_latest_closed
from superfusion.live.radar import compute_live_top2_radar, json_safe, preserve_top2_radar
from superfusion.live.schema import LEGACY_SF5_PROFILE_KEYS, LIVE_PROFILE_KEYS, validate_paper_live_state
from superfusion.paper.metrics import max_drawdown, summarize_paper_state
from superfusion.paper.portfolio import build_portfolio_from_config
from superfusion.profiles import get_profile, v7_champion_weights
from superfusion.safety import assert_paper_only
from superfusion.universe import (
    V7_ACTIVE_UNIVERSE,
    V7_ACTIVE_UNIVERSE_SIZE,
    V7_DELISTED_SYMBOLS,
    assert_v7_universe,
)

LIVE_PROFILES = LIVE_PROFILE_KEYS
LIVE_CAPITAL = LIVE_CAPITAL_EUR
MAX_RECENT_EVENTS = 80


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _iso_from_open_ms(open_ms: int) -> str:
    close_ms = int(open_ms) + FOUR_H_MS
    return datetime.fromtimestamp(close_ms / 1000.0, tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _iso_from_ms(ms: int) -> str:
    return datetime.fromtimestamp(int(ms) / 1000.0, tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(json_safe(payload), indent=2, default=str, allow_nan=False),
        encoding="utf-8",
    )
    tmp.replace(path)


def _event_key(event: dict[str, Any]) -> tuple:
    return (
        event.get("profile"),
        event.get("type"),
        event.get("symbol"),
        event.get("sleeve"),
        event.get("reason"),
        event.get("bar_close_utc"),
    )


def merge_recent_events(
    prior_events: list[dict[str, Any]] | None,
    new_events: list[dict[str, Any]] | None,
    *,
    processed_new_bar: bool,
) -> list[dict[str, Any]]:
    prior = list(prior_events or [])
    if not processed_new_bar:
        return prior[-MAX_RECENT_EVENTS:]
    merged: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for event in prior + list(new_events or []):
        key = _event_key(event)
        if key in seen:
            continue
        seen.add(key)
        merged.append(event)
    return merged[-MAX_RECENT_EVENTS:]


def _backfill_opened_utc(pos: dict[str, Any], last_bar_ms: int | None) -> str:
    existing = pos.get("opened_utc")
    if existing:
        return str(existing)
    if pos.get("opened_ms") is not None:
        return _iso_from_ms(int(pos["opened_ms"]))
    held = int(pos.get("bars_held") or 0)
    if last_bar_ms is None:
        return _utc_now()
    opened_ms = int(last_bar_ms) - max(held - 1, 0) * FOUR_H_MS
    return _iso_from_ms(opened_ms)


def _unrealized_pnl_eur(pos: dict[str, Any]) -> float:
    if pos.get("is_pair") or ("notional_1" in pos and "notional" not in pos):
        n1 = float(pos.get("notional_1") or 0.0)
        n2 = float(pos.get("notional_2") or 0.0)
        d1 = int(pos.get("dir") or 0)
        d2 = int(pos.get("btc_dir") or 0)
        px1 = float(pos.get("last_px") or 0.0)
        e1 = float(pos.get("entry_px") or 0.0)
        px2 = float(pos.get("btc_last_px") or 0.0)
        e2 = float(pos.get("btc_entry_px") or 0.0)
        u1 = n1 * d1 * (px1 / e1 - 1.0) if e1 else 0.0
        u2 = n2 * d2 * (px2 / e2 - 1.0) if e2 else 0.0
        fees = float(pos.get("efee_1") or 0.0) + float(pos.get("efee_2") or 0.0)
        funding = float(pos.get("fund_1") or 0.0) + float(pos.get("fund_2") or 0.0)
        return round(u1 + u2 - fees + funding, 4)
    notional = float(pos.get("notional") or 0.0)
    direction = int(pos.get("dir") or 0)
    last_px = float(pos.get("last_px") or 0.0)
    entry_px = float(pos.get("entry_px") or 0.0)
    entry_fee = float(pos.get("entry_fee") or 0.0)
    funding_pnl = float(pos.get("funding_pnl") or 0.0)
    if entry_px <= 0.0:
        return 0.0
    return round(notional * direction * (last_px / entry_px - 1.0) - entry_fee + funding_pnl, 4)


def enrich_open_position(pos: dict[str, Any], last_bar_ms: int | None = None) -> dict[str, Any]:
    out = dict(pos)
    direction = int(out.get("dir") or 0)
    out["opened_utc"] = _backfill_opened_utc(out, last_bar_ms)
    out["side"] = "LONG" if direction == 1 else "SHORT"
    pnl = _unrealized_pnl_eur(out)
    margin = float(out.get("margin") or 0.0)
    out["unrealized_pnl_eur"] = pnl
    out["unrealized_pnl_pct"] = round((pnl / margin) * 100.0, 2) if margin > 0.0 else 0.0
    return out


def _empty_profile_export(name: str) -> dict[str, Any]:
    profile = get_profile(name)
    return {
        "label": profile.summary_en,
        "initial_capital_eur": LIVE_CAPITAL,
        "current_balance_eur": LIVE_CAPITAL,
        "cumulative_gain_pct": 0.0,
        "current_drawdown_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "total_trades": 0,
        "open_positions_count": 0,
        "liquidations": 0,
        "equity_curve": [],
        "open_positions": [],
        "closed_trades": [],
    }


def export_profile(state: dict[str, Any]) -> dict[str, Any]:
    summary = summarize_paper_state(state)
    init_cap = float(state.get("initial_capital", LIVE_CAPITAL))
    hist = state.get("equity_history") or []
    equity = [float(x["equity"]) for x in hist]
    curve = []
    peak = init_cap
    current_dd = 0.0
    for row in hist:
        eq = float(row["equity"])
        peak = max(peak, eq)
        current_dd = (eq / peak - 1.0) * 100.0 if peak else 0.0
        curve.append({"bar_close_utc": row.get("ts"), "equity_eur": eq})
    max_dd = max_drawdown(np.array(equity, dtype=float), init_cap) * 100.0 if equity else 0.0
    trades = state.get("closed_trades") or []
    last_bar_ms = state.get("last_bar_ms")
    open_positions = [
        enrich_open_position(pos, int(last_bar_ms) if last_bar_ms is not None else None)
        for pos in (state.get("open_positions") or [])
    ]
    return {
        "label": get_profile(str(state.get("profile"))).summary_en,
        "initial_capital_eur": init_cap,
        "current_balance_eur": float(summary["equity"]),
        "cumulative_gain_pct": (float(summary["equity"]) / init_cap - 1.0) * 100.0 if init_cap else 0.0,
        "current_drawdown_pct": current_dd,
        "max_drawdown_pct": max_dd,
        "total_trades": len(trades),
        "open_positions_count": len(open_positions),
        "liquidations": int(summary["n_liq"]),
        "equity_curve": curve or [{"bar_close_utc": _utc_now(), "equity_eur": init_cap}],
        "open_positions": open_positions,
        "closed_trades": trades[-200:],
    }


def _cfg_for(profile: str, cache_dir: Path, fixture_mode: bool, model_path: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.profile = profile
    cfg.capital_eur = LIVE_CAPITAL
    cfg.cache_dir = cache_dir
    cfg.fixture_mode = fixture_mode
    cfg.train_if_missing = True
    cfg.model_path = model_path
    cfg.symbols = None
    cfg.validate()
    return cfg


def _model_hash(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest[:16]


def _trained_until_utc(model_path: Path) -> str | None:
    predictor = V4Predictor()
    predictor.load_model(model_path)
    if predictor.cutoff_ms is None:
        return None
    return datetime.fromtimestamp(int(predictor.cutoff_ms) / 1000.0, tz=UTC).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _assert_live_capital(prior: dict[str, Any], prior_feed: dict[str, Any]) -> None:
    profiles = prior.get("profiles") or {}
    for name, block in profiles.items():
        capital = block.get("initial_capital")
        if capital is not None and float(capital) != float(LIVE_CAPITAL):
            raise RuntimeError(
                f"Live state capital for {name} is {float(capital):.2f} EUR; "
                f"configured LIVE_CAPITAL is {LIVE_CAPITAL:.2f} EUR. "
                "Re-run with --reset-state to start cleanly."
            )
    feed_profiles = prior_feed.get("profiles") or {}
    for name, block in feed_profiles.items():
        capital = block.get("initial_capital_eur")
        if capital is not None and float(capital) != float(LIVE_CAPITAL):
            raise RuntimeError(
                f"Live feed capital for {name} is {float(capital):.2f} EUR; "
                f"configured LIVE_CAPITAL is {LIVE_CAPITAL:.2f} EUR. "
                "Re-run with --reset-state to start cleanly."
            )


def run_paper_live_step(
    state_dir: Path,
    cache_dir: Path,
    fixture_mode: bool = False,
    symbols: tuple[str, ...] | None = None,
    reset_state: bool = False,
) -> dict[str, Any]:
    """Run one idempotent PAPER TRADING step for the V7 champion profile."""
    assert_paper_only()
    if PAPER_ONLY is not True:
        raise RuntimeError("PAPER_ONLY lock failed")
    state_dir = Path(state_dir)
    cache_dir = Path(cache_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    state_path = state_dir / "state.json"
    feed_path = state_dir / "paper_live_state.json"
    model_path = state_dir / STABLE_ENSEMBLE_NAME

    if reset_state:
        for path in (state_path, feed_path):
            if path.exists():
                path.unlink()

    prior: dict[str, Any] = {}
    if state_path.exists():
        prior = json.loads(state_path.read_text(encoding="utf-8"))
        if prior.get("paper_only") is not True:
            raise RuntimeError("Refusing to load a state file that is not paper_only")
    prior_feed = _load_json(feed_path)
    if not reset_state:
        _assert_live_capital(prior, prior_feed)
    prior_events = [] if reset_state else list(prior_feed.get("recent_4h_events") or prior.get("recent_4h_events") or [])
    prior_profiles = prior.get("profiles") or {}
    if not reset_state and prior_profiles:
        if LIVE_PROFILE not in prior_profiles:
            raise RuntimeError(
                "Live state is still on the old SF5 profiles. Re-run with --reset-state "
                "to start the V7 champion cleanly at 346.00 EUR."
            )
        if prior.get("strategy_version") not in {None, STRATEGY_VERSION}:
            raise RuntimeError(
                f"Live state strategy_version={prior.get('strategy_version')} does not match "
                f"{STRATEGY_VERSION}. Re-run with --reset-state."
            )

    created = _utc_now() if reset_state or not prior.get("created_utc") else prior.get("created_utc")
    requested = list(symbols) if symbols is not None else list(V7_ACTIVE_UNIVERSE)
    mkt = load_market_data(
        cache_dir,
        symbols=requested,
        fixture_mode=fixture_mode,
        refresh=not fixture_mode,
    )
    if symbols is None and not fixture_mode:
        assert_v7_universe(mkt.symbols)
        if mkt.n_s < V7_ACTIVE_UNIVERSE_SIZE:
            raise RuntimeError(
                f"PAPER TRADING live runner requires universe_size={V7_ACTIVE_UNIVERSE_SIZE}"
            )
        last_close = mkt.close[-1]
        empty = [
            sym
            for i, sym in enumerate(mkt.symbols)
            if sym in set(V7_ACTIVE_UNIVERSE) and not np.isfinite(last_close[i])
        ]
        if empty:
            raise RuntimeError(
                "PAPER TRADING V7 active symbols missing real non-empty bars: " + ",".join(empty)
            )
    last_open_ms = int(mkt.times[-1])
    last_bar_utc = _iso_from_open_ms(last_open_ms)
    if not fixture_mode:
        assert_last_bar_matches_latest_closed(last_bar_utc)

    profile_states: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    prior_profiles = prior.get("profiles") or {}
    processed_new_bar = False

    for name in LIVE_PROFILES:
        cfg = _cfg_for(name, cache_dir, fixture_mode, model_path)
        port = build_portfolio_from_config(mkt, cfg)
        prev = prior_profiles.get(name)
        before_trades = 0
        if prev:
            if prev.get("profile") not in {None, name, LIVE_PROFILE}:
                raise RuntimeError(
                    f"Live state profile {prev.get('profile')} is not {LIVE_PROFILE}. "
                    "Re-run with --reset-state after the V7 upgrade."
                )
            if prev.get("profile") and prev.get("profile") != name:
                raise RuntimeError(
                    f"Live state still holds {prev.get('profile')}; re-run with --reset-state for V7."
                )
            port.load_state(prev)
            before_trades = len(prev.get("closed_trades") or [])
            # Idempotent: already processed this closed bar.
            if prev.get("last_bar_ms") is not None and int(prev["last_bar_ms"]) >= last_open_ms:
                profile_states[name] = prev
                continue
            processed_new_bar = True
            port.step_new_bars(catch_up=True)
        else:
            # First run: initialize at LIVE_CAPITAL and process the latest closed bar only.
            processed_new_bar = True
            port.step_new_bars(catch_up=False)
        new_state = port.to_state()
        profile_states[name] = new_state
        for tr in (new_state.get("closed_trades") or [])[before_trades:]:
            events.append(
                {
                    "profile": name,
                    "type": "close",
                    "symbol": tr.get("sym"),
                    "reason": tr.get("exit_reason"),
                    "pnl_eur": tr.get("net_pnl"),
                    "bar_close_utc": last_bar_utc,
                    "mode": PAPER_TRADING_LABEL,
                }
            )
        for pos in new_state.get("open_positions") or []:
            events.append(
                {
                    "profile": name,
                    "type": "open_or_hold",
                    "symbol": pos.get("sym"),
                    "sleeve": pos.get("sleeve"),
                    "bar_close_utc": last_bar_utc,
                    "mode": PAPER_TRADING_LABEL,
                }
            )

    recent_events = merge_recent_events(prior_events, events, processed_new_bar=processed_new_bar)
    prior_radar = None if reset_state else (prior_feed.get("top2_radar") or prior.get("top2_radar"))
    top2_radar = preserve_top2_radar(
        prior_radar,
        last_bar_utc=last_bar_utc,
        processed_new_bar=processed_new_bar or reset_state,
    )
    if top2_radar is None:
        top2_radar = compute_live_top2_radar(
            mkt,
            bar_close_utc=last_bar_utc,
            cache_dir=cache_dir,
            train_if_missing=True,
            model_path=model_path,
            persist_paths=[model_path, cache_dir / STABLE_ENSEMBLE_NAME],
        )
    if top2_radar.get("model_mode") != MODEL_MODE_ML or top2_radar.get("is_trained") is not True:
        raise RuntimeError(
            "PAPER TRADING live runner refused a non-ensemble V4 score: "
            f"model_mode={top2_radar.get('model_mode')} is_trained={top2_radar.get('is_trained')}"
        )
    if not model_path.exists():
        raise RuntimeError(f"Trained V4 ensemble artifact missing at {model_path}")

    weights = v7_champion_weights()
    provenance = {
        "strategy_version": STRATEGY_VERSION,
        "model_mode": MODEL_MODE_ML,
        "is_trained": True,
        "model_version": _model_hash(model_path),
        "trained_until_utc": _trained_until_utc(model_path) or top2_radar.get("model_cutoff_utc"),
        "tau": top2_radar.get("tau_top2"),
        "universe_size": V7_ACTIVE_UNIVERSE_SIZE,
        "delisted_symbols": sorted(V7_DELISTED_SYMBOLS),
        "paper_only": True,
        "weights": weights,
        "sl_multipliers": {"H75": H75_SL_SCALE, "NL": NL_SL_SCALE},
        "e4_weight_configurable": True,
        "leakfree": "PA_lag1 + qvol_lag1",
        "dvol_status": getattr(mkt, "dvol_status", "fresh"),
    }
    exported = export_profile(profile_states[LIVE_PROFILE])
    feed_profiles = {LIVE_PROFILE: exported}
    for alias in LEGACY_SF5_PROFILE_KEYS:
        # Keep the previous dashboard keys pointed at the V7 champion book.
        feed_profiles[alias] = dict(exported)

    state_payload = {
        "mode": PAPER_TRADING_LABEL,
        "paper_only": True,
        "created_utc": created,
        "updated_at_utc": _utc_now(),
        "last_bar_utc": last_bar_utc,
        "last_bar_ms": last_open_ms,
        "profiles": profile_states,
        "recent_4h_events": recent_events,
        "top2_radar": top2_radar,
        **provenance,
    }
    feed = {
        "schema_version": 1,
        "paper_only": True,
        "updated_at_utc": state_payload["updated_at_utc"],
        "last_bar_utc": last_bar_utc,
        "created_utc": created,
        "recent_4h_events": recent_events,
        "top2_radar": top2_radar,
        "profiles": feed_profiles,
        **provenance,
    }
    validate_paper_live_state(feed)
    _atomic_write(state_path, state_payload)
    _atomic_write(feed_path, feed)
    return feed
