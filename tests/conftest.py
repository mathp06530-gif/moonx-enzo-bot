from __future__ import annotations

from pathlib import Path

import pytest

from superfusion.data.fixtures import build_fixture_frames
from superfusion.data.market import build_market_from_frames
from superfusion.universe import UNIVERSE_40


@pytest.fixture
def fixture_symbols() -> tuple[str, ...]:
    return UNIVERSE_40[:16]


@pytest.fixture
def market(fixture_symbols):
    frames = build_fixture_frames(symbols=fixture_symbols, n_bars=360, seed=11)
    return build_market_from_frames(frames, symbols=list(fixture_symbols))


@pytest.fixture
def tmp_cfg(tmp_path: Path, fixture_symbols):
    from superfusion.config import AppConfig

    cfg = AppConfig()
    cfg.fixture_mode = True
    cfg.cache_dir = tmp_path / "cache"
    cfg.state_dir = tmp_path / "state"
    cfg.paper_state = tmp_path / "state" / "paper_state.json"
    cfg.trades_jsonl = tmp_path / "state" / "trades.jsonl"
    cfg.trades_csv = tmp_path / "state" / "trades.csv"
    cfg.equity_csv = tmp_path / "state" / "equity.csv"
    cfg.html_path = tmp_path / "reports" / "paper_dashboard.html"
    cfg.model_path = tmp_path / "models" / "v4.txt"
    cfg.symbols = fixture_symbols
    cfg.train_if_missing = True
    cfg.use_capacity_caps = True
    return cfg
