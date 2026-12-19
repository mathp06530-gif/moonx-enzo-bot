"""Idempotent 4H PAPER TRADING runner for the three live SF5 profiles."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from superfusion.config import AppConfig
from superfusion.constants import FOUR_H_MS, PAPER_ONLY, PAPER_TRADING_LABEL
from superfusion.data.market import load_market_data
from superfusion.live.schema import LIVE_PROFILE_KEYS, validate_paper_live_state
from superfusion.paper.metrics import max_drawdown, summarize_paper_state
from superfusion.paper.portfolio import build_portfolio_from_config
from superfusion.profiles import get_profile
from superfusion.safety import assert_paper_only
from superfusion.universe import UNIVERSE_40

LIVE_PROFILES = LIVE_PROFILE_KEYS
LIVE_CAPITAL = 246.0


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _iso_from_open_ms(open_ms: int) -> str:
    close_ms = int(open_ms) + FOUR_H_MS
    return datetime.fromtimestamp(close_ms / 1000.0, tz=UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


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
    return {
        "label": get_profile(str(state.get("profile"))).summary_en,
        "initial_capital_eur": init_cap,
        "current_balance_eur": float(summary["equity"]),
        "cumulative_gain_pct": (float(summary["equity"]) / init_cap - 1.0) * 100.0 if init_cap else 0.0,
        "current_drawdown_pct": current_dd,
        "max_drawdown_pct": max_dd,
        "total_trades": len(trades),
        "liquidations": int(summary["n_liq"]),
        "equity_curve": curve or [{"bar_close_utc": _utc_now(), "equity_eur": init_cap}],
        "open_positions": state.get("open_positions") or [],
        "closed_trades": trades[-200:],
    }


def _cfg_for(profile: str, cache_dir: Path, fixture_mode: bool) -> AppConfig:
    cfg = AppConfig()
    cfg.profile = profile
    cfg.capital_eur = LIVE_CAPITAL
    cfg.cache_dir = cache_dir
    cfg.fixture_mode = fixture_mode
    cfg.train_if_missing = True
    cfg.symbols = None
    cfg.validate()
    return cfg


def run_paper_live_step(
    state_dir: Path,
    cache_dir: Path,
    fixture_mode: bool = False,
    symbols: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Run one idempotent PAPER TRADING step for the three live SF5 profiles."""
    assert_paper_only()
    if PAPER_ONLY is not True:
        raise RuntimeError("PAPER_ONLY lock failed")
    state_dir = Path(state_dir)
    cache_dir = Path(cache_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    state_path = state_dir / "state.json"
    feed_path = state_dir / "paper_live_state.json"

    prior: dict[str, Any] = {}
    if state_path.exists():
        prior = json.loads(state_path.read_text(encoding="utf-8"))
        if prior.get("paper_only") is not True:
            raise RuntimeError("Refusing to load a state file that is not paper_only")

    created = prior.get("created_utc") or _utc_now()
    mkt = load_market_data(
        cache_dir,
        symbols=list(symbols) if symbols is not None else list(UNIVERSE_40),
        fixture_mode=fixture_mode,
        refresh=not fixture_mode,
    )
    last_open_ms = int(mkt.times[-1])
    last_bar_utc = _iso_from_open_ms(last_open_ms)

    profile_states: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    prior_profiles = prior.get("profiles") or {}

    for name in LIVE_PROFILES:
        cfg = _cfg_for(name, cache_dir, fixture_mode)
        port = build_portfolio_from_config(mkt, cfg)
        prev = prior_profiles.get(name)
        before_trades = 0
        if prev:
            port.load_state(prev)
            before_trades = len(prev.get("closed_trades") or [])
            # Idempotent: already processed this closed bar.
            if prev.get("last_bar_ms") is not None and int(prev["last_bar_ms"]) >= last_open_ms:
                profile_states[name] = prev
                continue
            port.step_new_bars(catch_up=True)
        else:
            # First run: initialize at 246 EUR and process the latest closed bar only.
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

    state_payload = {
        "mode": PAPER_TRADING_LABEL,
        "paper_only": True,
        "created_utc": created,
        "updated_at_utc": _utc_now(),
        "last_bar_utc": last_bar_utc,
        "last_bar_ms": last_open_ms,
        "profiles": profile_states,
    }
    feed = {
        "schema_version": 1,
        "paper_only": True,
        "updated_at_utc": state_payload["updated_at_utc"],
        "last_bar_utc": last_bar_utc,
        "created_utc": created,
        "recent_4h_events": events[-80:],
        "profiles": {name: export_profile(profile_states[name]) for name in LIVE_PROFILES},
    }
    validate_paper_live_state(feed)
    _atomic_write(state_path, state_payload)
    _atomic_write(feed_path, feed)
    return feed
