import importlib.util
from pathlib import Path

from superfusion.data.fixtures import write_fixtures
from superfusion.universe import UNIVERSE_40


def _load_replay():
    path = Path(__file__).resolve().parents[1] / "scripts" / "replay_v7_parity.py"
    spec = importlib.util.spec_from_file_location("replay_v7_parity", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_seven_day_closed_bar_parity_replay(tmp_path: Path):
    cache = tmp_path / "cache"
    write_fixtures(cache, symbols=UNIVERSE_40, n_bars=280)
    replay = _load_replay()
    summary = replay.run_replay(cache, fixture_mode=True)
    assert summary["match"] is True
    assert summary["universe_size"] == 40
    assert summary["replay_bars"] == 42
    assert summary["h75_sl_scale"] == 1.6
    assert summary["nl_sl_scale"] == 0.8
    assert summary["fee_rt"] == 0.0014
    assert summary["end_equity"] > 0
    assert summary["model_trained"] is True
