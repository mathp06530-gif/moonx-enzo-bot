import json
from pathlib import Path

from superfusion.constants import PAPER_ONLY
from superfusion.data.fixtures import write_fixtures
from superfusion.live.runner import LIVE_PROFILES, enrich_open_position, run_paper_live_step
from superfusion.live.schema import validate_paper_live_state
from superfusion.universe import UNIVERSE_40


def test_paper_only_lock_for_live_runner():
    assert PAPER_ONLY is True


def test_live_runner_schema_and_idempotency(tmp_path: Path):
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    write_fixtures(cache, symbols=UNIVERSE_40[:16], n_bars=240)
    feed1 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed1)
    assert set(feed1["profiles"]) == set(LIVE_PROFILES)
    assert feed1["top2_radar"]["model_mode"] == "ml_ensemble"
    assert feed1["top2_radar"]["is_trained"] is True
    for name in LIVE_PROFILES:
        assert feed1["profiles"][name]["initial_capital_eur"] == 346.0
    first_state = json.loads((state / "state.json").read_text(encoding="utf-8"))
    last_bars = {k: v["last_bar_ms"] for k, v in first_state["profiles"].items()}
    balances = {k: feed1["profiles"][k]["current_balance_eur"] for k in LIVE_PROFILES}

    feed2 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed2)
    second_state = json.loads((state / "state.json").read_text(encoding="utf-8"))
    assert {k: v["last_bar_ms"] for k, v in second_state["profiles"].items()} == last_bars
    for name in LIVE_PROFILES:
        assert feed2["profiles"][name]["current_balance_eur"] == balances[name]
        assert feed2["profiles"][name]["initial_capital_eur"] == 346.0
        assert feed2["paper_only"] is True


def test_same_bar_rerun_preserves_recent_4h_events(tmp_path: Path):
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    write_fixtures(cache, symbols=UNIVERSE_40[:16], n_bars=240)
    feed1 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    feed_path = state / "paper_live_state.json"
    seeded = list(feed1.get("recent_4h_events") or [])
    if not seeded:
        seeded = [
            {
                "profile": LIVE_PROFILES[0],
                "type": "open_or_hold",
                "symbol": "BTCUSDT",
                "sleeve": "V4",
                "bar_close_utc": feed1["last_bar_utc"],
                "mode": "PAPER TRADING",
            }
        ]
        feed1["recent_4h_events"] = seeded
        feed_path.write_text(json.dumps(feed1, indent=2), encoding="utf-8")
        state_payload = json.loads((state / "state.json").read_text(encoding="utf-8"))
        state_payload["recent_4h_events"] = seeded
        (state / "state.json").write_text(json.dumps(state_payload, indent=2), encoding="utf-8")

    feed2 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed2)
    assert feed2["recent_4h_events"] == seeded
    assert feed2["last_bar_utc"] == feed1["last_bar_utc"]


def test_enriched_open_positions_and_counts(tmp_path: Path):
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    write_fixtures(cache, symbols=UNIVERSE_40[:16], n_bars=240)
    feed = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed)
    saw_position = False
    for name in LIVE_PROFILES:
        block = feed["profiles"][name]
        assert block["open_positions_count"] == len(block["open_positions"])
        assert block["total_trades"] == len(block["closed_trades"])
        for pos in block["open_positions"]:
            saw_position = True
            assert pos["side"] in {"LONG", "SHORT"}
            assert pos["side"] == ("LONG" if int(pos["dir"]) == 1 else "SHORT")
            assert isinstance(pos["opened_utc"], str) and pos["opened_utc"]
            assert "unrealized_pnl_eur" in pos
            assert "unrealized_pnl_pct" in pos
            expected = enrich_open_position(pos)
            assert pos["unrealized_pnl_eur"] == expected["unrealized_pnl_eur"]
            if float(pos.get("margin") or 0.0) > 0:
                assert pos["unrealized_pnl_pct"] == expected["unrealized_pnl_pct"]
    if not saw_position:
        sample = {
            "dir": -1,
            "notional": 10.0,
            "entry_px": 100.0,
            "last_px": 90.0,
            "entry_fee": 0.014,
            "funding_pnl": 0.002,
            "margin": 2.0,
            "bars_held": 2,
        }
        enriched = enrich_open_position(sample, last_bar_ms=1_700_000_000_000)
        assert enriched["side"] == "SHORT"
        assert enriched["unrealized_pnl_eur"] == round(10.0 * -1 * (90.0 / 100.0 - 1.0) - 0.014 + 0.002, 4)
        assert enriched["unrealized_pnl_pct"] == round((enriched["unrealized_pnl_eur"] / 2.0) * 100.0, 2)
        assert enriched["opened_utc"].endswith("Z")


def test_reset_state_starts_clean_at_live_capital(tmp_path: Path):
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    write_fixtures(cache, symbols=UNIVERSE_40[:16], n_bars=240)
    run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    dirty = json.loads((state / "state.json").read_text(encoding="utf-8"))
    for block in dirty["profiles"].values():
        block["initial_capital"] = 246.0
        block["closed_trades"] = [{"sym": "BTCUSDT", "net_pnl": 1.0}]
    (state / "state.json").write_text(json.dumps(dirty), encoding="utf-8")
    feed_dirty = json.loads((state / "paper_live_state.json").read_text(encoding="utf-8"))
    for block in feed_dirty["profiles"].values():
        block["initial_capital_eur"] = 246.0
        block["closed_trades"] = [{"sym": "BTCUSDT"}]
        block["total_trades"] = 1
    (state / "paper_live_state.json").write_text(json.dumps(feed_dirty), encoding="utf-8")

    feed = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16], reset_state=True)
    validate_paper_live_state(feed)
    assert isinstance(feed["created_utc"], str) and feed["created_utc"]
    assert feed["top2_radar"]["model_mode"] == "ml_ensemble"
    assert feed["top2_radar"]["is_trained"] is True
    assert (state / "v4_ensemble.joblib").exists()
    for name in LIVE_PROFILES:
        block = feed["profiles"][name]
        assert block["initial_capital_eur"] == 346.0
        assert block["closed_trades"] == []
        assert block["total_trades"] == 0
        assert block["equity_curve"]
        assert abs(float(block["current_balance_eur"]) - 346.0) < 20.0


def test_enrich_open_position_formula_matches_spec():
    pos = {
        "dir": 1,
        "notional": 19.444303039115265,
        "entry_px": 0.1335,
        "last_px": 0.1321,
        "entry_fee": 0.013847307610291739,
        "funding_pnl": -0.00012249910914642617,
        "margin": 4.320956230914503,
        "bars_held": 2,
    }
    out = enrich_open_position(pos, last_bar_ms=1_766_188_800_000)
    expected = round(19.444303039115265 * 1 * (0.1321 / 0.1335 - 1.0) - 0.013847307610291739 + -0.00012249910914642617, 4)
    assert out["side"] == "LONG"
    assert out["unrealized_pnl_eur"] == expected
    assert out["unrealized_pnl_pct"] == round((expected / pos["margin"]) * 100.0, 2)
    assert out["opened_utc"]
