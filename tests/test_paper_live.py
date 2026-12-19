import json
from pathlib import Path

from superfusion.constants import PAPER_ONLY
from superfusion.data.fixtures import write_fixtures
from superfusion.live.runner import LIVE_PROFILES, run_paper_live_step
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
    first_state = json.loads((state / "state.json").read_text(encoding="utf-8"))
    last_bars = {k: v["last_bar_ms"] for k, v in first_state["profiles"].items()}
    balances = {k: feed1["profiles"][k]["current_balance_eur"] for k in LIVE_PROFILES}

    feed2 = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40[:16])
    validate_paper_live_state(feed2)
    second_state = json.loads((state / "state.json").read_text(encoding="utf-8"))
    assert {k: v["last_bar_ms"] for k, v in second_state["profiles"].items()} == last_bars
    for name in LIVE_PROFILES:
        assert feed2["profiles"][name]["current_balance_eur"] == balances[name]
        assert feed2["profiles"][name]["initial_capital_eur"] == 246.0
        assert feed2["paper_only"] is True
