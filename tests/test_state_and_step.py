from superfusion.data.fixtures import write_fixtures
from superfusion.data.market import load_market_data
from superfusion.paper.portfolio import build_portfolio_from_config
from superfusion.paper.state import PaperStateStore


def test_idempotent_state_persistence(tmp_cfg):
    write_fixtures(tmp_cfg.cache_dir, symbols=tmp_cfg.symbols, n_bars=240)
    mkt = load_market_data(tmp_cfg.cache_dir, symbols=tmp_cfg.symbols, fixture_mode=False, refresh=False)
    # load_market_data without fixture_mode still reads cache; disable refresh.
    port = build_portfolio_from_config(mkt, tmp_cfg)
    port.step_new_bars(catch_up=True)
    store = PaperStateStore(tmp_cfg.paper_state, tmp_cfg.trades_jsonl, tmp_cfg.trades_csv, tmp_cfg.equity_csv)
    store.save(port.to_state())
    first = store.load()
    port2 = build_portfolio_from_config(mkt, tmp_cfg)
    port2.load_state(first)
    stepped = port2.step_new_bars(catch_up=True)
    assert stepped == []
    second = port2.to_state()
    assert second["last_bar_ms"] == first["last_bar_ms"]
    assert abs(second["equity_history"][-1]["equity"] - first["equity_history"][-1]["equity"]) < 1e-9


def test_offline_end_to_end_paper_step(tmp_cfg):
    write_fixtures(tmp_cfg.cache_dir, symbols=tmp_cfg.symbols, n_bars=240)
    mkt = load_market_data(tmp_cfg.cache_dir, symbols=list(tmp_cfg.symbols), fixture_mode=False, refresh=False)
    port = build_portfolio_from_config(mkt, tmp_cfg)
    stepped = port.step_new_bars(catch_up=True)
    assert len(stepped) == mkt.n_t
    state = port.to_state()
    assert state["mode"] == "PAPER TRADING"
    assert state["paper_only"] is True
    assert state["equity_history"]
    assert state["equity_history"][-1]["equity"] > 0
