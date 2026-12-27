from pathlib import Path

import numpy as np
import pytest

from superfusion.config import AppConfig
from superfusion.constants import (
    FEE_RT_1X,
    H75_SL_SCALE,
    LIVE_CAPITAL_EUR,
    LIVE_PROFILE,
    NL_SL_SCALE,
    PAPER_ONLY,
    STRATEGY_VERSION,
)
from superfusion.data.fixtures import write_fixtures
from superfusion.data.market import load_market_data
from superfusion.engines.features import build_feature_frame
from superfusion.engines.v4_sniper import load_or_train_ensemble
from superfusion.live.runner import LIVE_PROFILES, run_paper_live_step
from superfusion.live.schema import LEGACY_SF5_PROFILE_KEYS, validate_paper_live_state
from superfusion.paper.leakfree import qvol_lag1
from superfusion.paper.portfolio import build_portfolio_from_config
from superfusion.paper.risk import resolve_v4_sl_lev_scaled
from superfusion.profiles import get_profile, v7_champion_weights
from superfusion.universe import UNIVERSE_40, UNIVERSE_SIZE

V7_SYMBOLS = (
    "1000PEPEUSDT",
    "AAVEUSDT",
    "ADAUSDT",
    "ALGOUSDT",
    "APTUSDT",
    "ARBUSDT",
    "ATOMUSDT",
    "AVAXUSDT",
    "BCHUSDT",
    "BNBUSDT",
    "BTCUSDT",
    "CRVUSDT",
    "DOGEUSDT",
    "DOTUSDT",
    "DYDXUSDT",
    "ETCUSDT",
    "ETHUSDT",
    "FILUSDT",
    "FTMUSDT",
    "GALAUSDT",
    "HBARUSDT",
    "IMXUSDT",
    "INJUSDT",
    "LDOUSDT",
    "LINKUSDT",
    "LTCUSDT",
    "MANAUSDT",
    "MKRUSDT",
    "NEARUSDT",
    "OPUSDT",
    "RUNEUSDT",
    "SANDUSDT",
    "SNXUSDT",
    "SOLUSDT",
    "SUIUSDT",
    "TRXUSDT",
    "UNIUSDT",
    "VETUSDT",
    "XLMUSDT",
    "XRPUSDT",
)


def test_paper_only_is_hard_enforced():
    assert PAPER_ONLY is True
    from superfusion.safety import assert_paper_only

    assert_paper_only()


def test_exact_40_v7_symbols_and_sl_multipliers():
    assert UNIVERSE_SIZE == 40
    assert UNIVERSE_40 == V7_SYMBOLS
    assert len(set(UNIVERSE_40)) == 40
    assert H75_SL_SCALE == 1.6
    assert NL_SL_SCALE == 0.8
    sl, _lev = resolve_v4_sl_lev_scaled(7.5, 0.04)
    assert sl * H75_SL_SCALE == pytest.approx(sl * 1.6)
    profile = get_profile(LIVE_PROFILE)
    weights = {s.key: s.weight for s in profile.sleeves}
    assert weights == v7_champion_weights()
    assert abs(sum(weights.values()) - 1.0) < 1e-12
    assert FEE_RT_1X == 0.0014
    assert LIVE_CAPITAL_EUR == 346.0


def test_missing_model_artifact_raises_in_production(tmp_path: Path):
    cache = tmp_path / "cache"
    write_fixtures(cache, symbols=UNIVERSE_40[:8], n_bars=220)
    mkt = load_market_data(cache, symbols=list(UNIVERSE_40[:8]), fixture_mode=True, refresh=False)
    features = build_feature_frame(mkt)
    missing = tmp_path / "missing.joblib"
    with pytest.raises(RuntimeError, match="not trained"):
        load_or_train_ensemble(
            features,
            cache_dir=tmp_path / "empty_cache",
            model_path=missing,
            train_if_missing=False,
            strict=True,
        )


def test_corrupt_model_artifact_raises_loudly(tmp_path: Path):
    cache = tmp_path / "cache"
    write_fixtures(cache, symbols=UNIVERSE_40[:8], n_bars=220)
    mkt = load_market_data(cache, symbols=list(UNIVERSE_40[:8]), fixture_mode=True, refresh=False)
    features = build_feature_frame(mkt)
    bad = tmp_path / "v4_ensemble.joblib"
    bad.write_bytes(b"not-a-model")
    with pytest.raises(RuntimeError, match="corrupt|unreadable|artifact"):
        load_or_train_ensemble(
            features,
            cache_dir=tmp_path / "empty_cache",
            model_path=bad,
            train_if_missing=False,
            strict=True,
        )


def test_qvol_lag1_is_previous_bar():
    cache_frames_symbols = UNIVERSE_40[:4]
    from superfusion.data.fixtures import build_fixture_frames
    from superfusion.data.market import build_market_from_frames

    mkt = build_market_from_frames(build_fixture_frames(symbols=cache_frames_symbols, n_bars=20), symbols=list(cache_frames_symbols))
    lagged = qvol_lag1(mkt)
    assert np.isnan(lagged[0]).all()
    np.testing.assert_allclose(lagged[1:], mkt.qvol[:-1], equal_nan=True)


def test_paper_live_state_schema_backward_compatible(tmp_path: Path):
    cache = tmp_path / "cache"
    state = tmp_path / "state"
    write_fixtures(cache, symbols=UNIVERSE_40, n_bars=240)
    feed = run_paper_live_step(state, cache, fixture_mode=True, symbols=UNIVERSE_40)
    validate_paper_live_state(feed)
    assert feed["schema_version"] == 1
    assert feed["paper_only"] is True
    assert feed["strategy_version"] == STRATEGY_VERSION
    assert feed["model_mode"] == "ml_ensemble"
    assert feed["is_trained"] is True
    assert feed["universe_size"] == 38
    assert feed["delisted_symbols"] == ["FTMUSDT", "MKRUSDT"]
    assert feed["weights"]["H75"] == 0.12
    assert feed["sl_multipliers"]["H75"] == 1.6
    assert feed["sl_multipliers"]["NL"] == 0.8
    assert LIVE_PROFILE in feed["profiles"]
    for key in ("updated_at_utc", "last_bar_utc", "created_utc", "recent_4h_events", "top2_radar"):
        assert key in feed
    for alias in LEGACY_SF5_PROFILE_KEYS:
        assert alias in feed["profiles"]
        block = feed["profiles"][alias]
        for field in (
            "label",
            "initial_capital_eur",
            "current_balance_eur",
            "equity_curve",
            "open_positions",
            "closed_trades",
        ):
            assert field in block
    assert set(LIVE_PROFILES) == {LIVE_PROFILE}


def test_v7_portfolio_uses_h75_and_nl_stops(tmp_path: Path):
    cache = tmp_path / "cache"
    write_fixtures(cache, symbols=UNIVERSE_40, n_bars=240)
    mkt = load_market_data(cache, symbols=list(UNIVERSE_40), fixture_mode=True, refresh=False)
    cfg = AppConfig()
    cfg.profile = LIVE_PROFILE
    cfg.capital_eur = 346.0
    cfg.cache_dir = cache
    cfg.fixture_mode = True
    cfg.model_path = tmp_path / "v4_ensemble.joblib"
    cfg.train_if_missing = True
    port = build_portfolio_from_config(mkt, cfg)
    assert set(port.sleeves) == {"V4", "H75", "Casc", "BC", "VRP", "NL", "E4", "E1"}
    assert port.sleeves["H75"].sl_scale == 1.6
    assert port.sleeves["NL"].sl_pct == pytest.approx(min(0.25, 0.78 / (2.0 * 1.25)) * 0.8)
    port.step_new_bars(catch_up=False)
    assert port.equity_history
    assert port.fee_rt == 0.0014
