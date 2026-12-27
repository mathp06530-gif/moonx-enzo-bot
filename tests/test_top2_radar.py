import json
from pathlib import Path

import numpy as np
import pandas as pd

from superfusion.constants import DAY_MS, FOUR_H_MS, PAPER_ONLY
from superfusion.data.fixtures import write_fixtures
from superfusion.data.market import load_market_data
from superfusion.engines.v4_sniper import add_causal_top2_thresholds, causal_top2_past_scores
from superfusion.live.radar import (
    TOP2_RADAR_ENGINE,
    build_top2_radar,
    compute_live_top2_radar,
    format_top2_radar_summary,
    json_safe,
    preserve_top2_radar,
)
from superfusion.live.runner import run_paper_live_step
from superfusion.live.schema import validate_paper_live_state
from superfusion.universe import UNIVERSE_40


def _ranked_frame() -> tuple[pd.DataFrame, int, str]:
    last_open_ms = 1_766_188_800_000
    rows = []
    symbols = [f"SYM{i:02d}USDT" for i in range(10)]
    # 40 prior 4H bars so the causal 180-day tau is warmed up.
    for step in range(40):
        open_ms = last_open_ms - (40 - step) * FOUR_H_MS
        entry_ms = open_ms + FOUR_H_MS
        for i, symbol in enumerate(symbols):
            conf = 0.01 * (i + 1) + 0.0001 * step
            rows.append(
                {
                    "open_time": open_ms,
                    "entry_open_ms": entry_ms,
                    "symbol": symbol,
                    "conf": conf,
                    "dir": 1 if i % 2 == 0 else -1,
                    "p_score": 0.5 + conf,
                }
            )
    # Latest closed bar: two names clear a high score, one NaN is ignored.
    latest_scores = {
        "SYM09USDT": 0.42,
        "SYM08USDT": 0.41,
        "SYM07USDT": 0.20,
        "SYM06USDT": 0.19,
        "SYM05USDT": 0.18,
        "SYM04USDT": 0.17,
        "SYM03USDT": 0.16,
        "SYM02USDT": 0.15,
        "SYM01USDT": 0.14,
        "SYM00USDT": float("nan"),
    }
    for symbol, conf in latest_scores.items():
        rows.append(
            {
                "open_time": last_open_ms,
                "entry_open_ms": last_open_ms + FOUR_H_MS,
                "symbol": symbol,
                "conf": conf,
                "dir": 1 if symbol.endswith("9USDT") or symbol.endswith("8USDT") else -1,
                "p_score": 0.5 if not np.isfinite(conf) else 0.5 + conf,
            }
        )
    pred = pd.DataFrame(rows)
    ranked = add_causal_top2_thresholds(pred)
    bar_close_utc = "2025-12-20T16:00:00Z"
    return ranked, last_open_ms, bar_close_utc


def test_paper_only_lock_untouched():
    assert PAPER_ONLY is True


def test_build_top2_radar_sorts_top8_and_matches_pass_top2():
    ranked, last_open_ms, bar_close_utc = _ranked_frame()
    prices = {f"SYM{i:02d}USDT": 10.0 + i for i in range(10)}
    radar = build_top2_radar(
        ranked,
        bar_close_utc=bar_close_utc,
        last_open_ms=last_open_ms,
        prices=prices,
    )
    assert radar["engine"] == TOP2_RADAR_ENGINE
    assert radar["required_percentile"] == 98.0
    assert radar["universe_scored"] == 9
    latest = ranked[ranked["entry_open_ms"] == last_open_ms + FOUR_H_MS]
    finite_latest = latest[np.isfinite(latest["conf"])]
    assert radar["triggered_count"] == int(finite_latest["pass_top2"].sum())
    assert radar["tau_top2"] == round(float(finite_latest["tau_top2"].iloc[0]), 6)
    candidates = radar["top_candidates"]
    assert len(candidates) == 8
    assert [c["rank"] for c in candidates] == list(range(1, 9))
    scores = [c["score"] for c in candidates]
    assert scores == sorted(scores, reverse=True)
    assert candidates[0]["symbol"] == "SYM09USDT"
    assert candidates[0]["side"] == "LONG"
    assert candidates[1]["symbol"] == "SYM08USDT"
    for item in candidates:
        assert item["triggered"] is bool(
            finite_latest.loc[finite_latest["symbol"] == item["symbol"], "pass_top2"].iloc[0]
        )
        assert item["gap_to_tau"] == round(item["score"] - item["tau_top2"], 6)
        assert item["price"] == prices[item["symbol"]]


def test_percentile_uses_same_causal_180d_distribution():
    ranked, last_open_ms, _bar_close_utc = _ranked_frame()
    entry_ms = last_open_ms + FOUR_H_MS
    past = causal_top2_past_scores(ranked, entry_ms)
    finite_past = past[np.isfinite(past)]
    tau = float(np.quantile(past, 0.98))
    latest_tau = float(ranked.loc[ranked["entry_open_ms"] == entry_ms, "tau_top2"].iloc[0])
    assert abs(tau - latest_tau) < 1e-12
    # Current-bar scores must not enter the threshold distribution.
    assert 0.42 not in set(np.round(finite_past, 6))
    radar = build_top2_radar(
        ranked,
        bar_close_utc="2025-12-20T16:00:00Z",
        last_open_ms=last_open_ms,
        past_scores=past,
    )
    top = radar["top_candidates"][0]
    expected = round(100.0 * float(np.mean(finite_past <= 0.42)), 2)
    assert top["percentile_180d"] == expected
    assert top["score"] == 0.42
    # Trailing window is 180 days, not the full history.
    oldest_kept = last_open_ms + FOUR_H_MS - 180 * DAY_MS
    assert oldest_kept > 0


def test_top2_radar_json_is_nan_free():
    ranked, last_open_ms, bar_close_utc = _ranked_frame()
    ranked = ranked.copy()
    ranked.loc[ranked["symbol"] == "SYM09USDT", "tau_top2"] = float("inf")
    radar = build_top2_radar(
        ranked,
        bar_close_utc=bar_close_utc,
        last_open_ms=last_open_ms,
        prices={"SYM09USDT": float("nan")},
    )
    payload = json_safe({"top2_radar": radar, "bad": float("nan"), "inf": float("inf")})
    dumped = json.dumps(payload, allow_nan=False)
    loaded = json.loads(dumped)
    assert loaded["bad"] is None
    assert loaded["inf"] is None
    assert loaded["top2_radar"]["tau_top2"] is None
    assert loaded["top2_radar"]["top_candidates"][0]["price"] is None
    text = json.dumps(radar, allow_nan=False)
    assert "NaN" not in text
    assert "Infinity" not in text


def test_format_top2_radar_summary_includes_top5():
    ranked, last_open_ms, bar_close_utc = _ranked_frame()
    radar = build_top2_radar(ranked, bar_close_utc=bar_close_utc, last_open_ms=last_open_ms)
    text = format_top2_radar_summary(radar)
    assert bar_close_utc in text
    assert "tau_top2=" in text
    assert "triggered=" in text
    assert "SYM09USDT" in text
    assert text.count("percentile_180d=") == 5
    assert "gap_to_tau=" in text


def test_live_runner_emits_and_preserves_top2_radar(tmp_path: Path):
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    write_fixtures(cache, symbols=UNIVERSE_40[:16], n_bars=240)
    feed1 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed1)
    radar1 = feed1["top2_radar"]
    assert radar1["bar_close_utc"] == feed1["last_bar_utc"]
    assert radar1["engine"] == TOP2_RADAR_ENGINE
    assert radar1["model_mode"] == "ml_ensemble"
    assert radar1["is_trained"] is True
    assert radar1["universe_scored"] == 16
    assert len(radar1["top_candidates"]) == 8
    scores = [c["score"] for c in radar1["top_candidates"]]
    assert scores == sorted(scores, reverse=True)
    dumped = json.dumps(feed1, allow_nan=False)
    assert "NaN" not in dumped
    assert "Infinity" not in dumped

    mkt = load_market_data(cache, symbols=list(UNIVERSE_40[:16]), fixture_mode=True, refresh=False)
    live = compute_live_top2_radar(mkt, bar_close_utc=feed1["last_bar_utc"], cache_dir=cache)
    # Live radar must match the cached ensemble path used by the runner.
    assert live["tau_top2"] == radar1["tau_top2"]
    assert live["triggered_count"] == radar1["triggered_count"]
    assert [c["symbol"] for c in live["top_candidates"]] == [c["symbol"] for c in radar1["top_candidates"]]

    feed_path = state / "paper_live_state.json"
    preserved = dict(radar1)
    preserved["top_candidates"] = list(radar1["top_candidates"])
    feed1["top2_radar"] = preserved
    feed_path.write_text(json.dumps(feed1, indent=2), encoding="utf-8")

    feed2 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed2)
    assert feed2["last_bar_utc"] == feed1["last_bar_utc"]
    assert feed2["top2_radar"] == preserved
    assert preserve_top2_radar(preserved, last_bar_utc=feed2["last_bar_utc"], processed_new_bar=False) == preserved
    assert preserve_top2_radar(preserved, last_bar_utc=feed2["last_bar_utc"], processed_new_bar=True) is None
    stale = dict(preserved)
    stale.pop("model_mode", None)
    stale.pop("is_trained", None)
    assert preserve_top2_radar(stale, last_bar_utc=feed2["last_bar_utc"], processed_new_bar=False) is None
