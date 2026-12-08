"""Parcours : position manuelle intouchée, stop obligatoire, fermeture si le stop n'est pas vu."""

from bot.config import Config
from bot.cycle import run_cycle
from bot.state_store import default_state
from bot.strategy import FOUR_H_MS


def _candles(count=260):
    start = 1_704_067_200_000
    price = 100.0
    rows = []
    for index in range(count):
        open_ = price
        close = price * 1.002
        rows.append(
            {
                "openTime": start + index * FOUR_H_MS,
                "open": open_,
                "high": max(open_, close) * 1.001,
                "low": min(open_, close) * 0.999,
                "close": close,
            }
        )
        price = close
    now = start + count * FOUR_H_MS + 60_000
    return rows, now


class FakeExchange:
    def __init__(self, candles, positions=None, hide_sl=False, bad_capital=False):
        self.candles = candles
        self.positions = list(positions or [])
        self.orders = []
        self.writes = []
        self.hide_sl = hide_sl
        self.bad_capital = bad_capital
        self.price = 200.0
        self._seq = 1

    def list_tools(self):
        return {
            "tools": [
                {
                    "name": "open_futures_position",
                    "description": 'degen mode (min 5 USDT margin). No published min notional.',
                }
            ]
        }

    def call_tool(self, name, arguments):
        if name == "get_account_overview":
            if self.bad_capital:
                return {"spot": {"balance": 21.7}}
            return {
                "futures": {"balance": 1000, "unrealizedPnl": 0, "equity": 1000, "freeMargin": 800}
            }
        if name == "list_futures_positions":
            return {"positions": [self._public_position(row) for row in self.positions]}
        if name == "list_futures_tp_sl_orders":
            if self.hide_sl:
                return {"orders": []}
            return {"orders": list(self.orders)}
        if name == "get_candles":
            return {"candles": self.candles}
        if name == "get_price":
            return {"price": self.price}
        if name == "get_futures_trade_history":
            return {"trades": []}
        if name == "open_futures_position":
            self.writes.append((name, dict(arguments)))
            pid = f"new-{arguments['symbol']}-{self._seq}"
            self._seq += 1
            self.positions.append(
                {
                    "positionId": pid,
                    "symbol": arguments["symbol"],
                    "side": arguments["side"],
                    "entryPrice": self.price,
                    "margin": arguments["marginUsdt"],
                    "leverage": arguments["leverage"],
                    "stopLossPrice": arguments["stopLossPrice"],
                }
            )
            self.orders.append({"positionId": pid, "stopLossPrice": arguments["stopLossPrice"]})
            return {"positionId": pid}
        if name == "set_futures_tp_sl":
            self.writes.append((name, dict(arguments)))
            if not self.hide_sl:
                self.orders = [row for row in self.orders if row["positionId"] != arguments["positionId"]]
                self.orders.append(
                    {"positionId": arguments["positionId"], "stopLossPrice": arguments["stopLossPrice"]}
                )
            return {"ok": True}
        if name == "close_futures_position":
            self.writes.append((name, dict(arguments)))
            self.positions = [row for row in self.positions if row["positionId"] != arguments["positionId"]]
            self.orders = [row for row in self.orders if row["positionId"] != arguments["positionId"]]
            return {"ok": True}
        raise AssertionError(name)

    def _public_position(self, row):
        if not self.hide_sl:
            return dict(row)
        copied = dict(row)
        copied.pop("stopLossPrice", None)
        return copied


def _cfg(tmp):
    return Config(
        dry_run=False,
        mode="BOOSTER",
        risk=0.03,
        force_strategy=False,
        min_notional=5,
        state_path=tmp / "state.json",
        journal_path=tmp / "journal.md",
        shapes_path=tmp / "shapes.json",
    )


def test_position_manuelle_btc_jamais_touchee_et_stop_present(tmp_path):
    candles, now = _candles()
    manual = {
        "positionId": "6b1851f9fafe177c9c226c27",
        "symbol": "BTC",
        "side": "long",
        "entryPrice": 90_000,
        "margin": 5,
        "leverage": 2,
        "stopLossPrice": 80_000,
    }
    exchange = FakeExchange(candles, positions=[manual])
    state = default_state()
    result = run_cycle(
        exchange,
        state,
        _cfg(tmp_path),
        dry_run=False,
        now_ms=now,
        sleeper=lambda _delay: None,
        read_attempts=1,
    )
    assert result.exit_code == 0
    symbols = [args["symbol"] for name, args in exchange.writes if name == "open_futures_position"]
    assert "BTC" not in symbols
    assert symbols  # d'autres cryptos peuvent s'ouvrir
    for name, args in exchange.writes:
        if name == "open_futures_position":
            assert args["marginMode"] == "isolated"
            assert args["mode"] == "futures"
            assert args["stopLossPrice"] > 0
            assert "takeProfitPrice" not in args
    assert "6b1851f9fafe177c9c226c27" not in state["positions"].get("BTC", {})
    assert "BTC" not in state["positions"]
    journal = (tmp_path / "journal.md").read_text(encoding="utf-8")
    assert "position manuelle" in journal
    assert "6b1851f9fafe177c9c226c27" in journal
    assert any(position["sl_confirmed"] is True for position in state["positions"].values())


def test_stop_non_confirme_ferme_la_position(tmp_path):
    candles, now = _candles()
    exchange = FakeExchange(candles, hide_sl=True)
    state = default_state()
    result = run_cycle(
        exchange,
        state,
        _cfg(tmp_path),
        dry_run=False,
        now_ms=now,
        sleeper=lambda _delay: None,
        read_attempts=1,
    )
    closed = [args for name, args in exchange.writes if name == "close_futures_position"]
    assert closed
    assert state["positions"] == {}
    assert result.exit_code == 1
    journal = (tmp_path / "journal.md").read_text(encoding="utf-8")
    assert "stop non confirmé" in journal.lower() or "STOP NON CONFIRMÉ" in journal or "fermée" in journal


def test_simulation_n_envoie_aucun_ordre(tmp_path):
    candles, now = _candles()
    exchange = FakeExchange(candles)
    state = default_state()
    result = run_cycle(
        exchange,
        state,
        _cfg(tmp_path),
        dry_run=True,
        now_ms=now,
        sleeper=lambda _delay: None,
        read_attempts=1,
    )
    assert exchange.writes == []
    assert state["positions"] == {}
    assert result.exit_code == 0
    journal = (tmp_path / "journal.md").read_text(encoding="utf-8")
    assert "SIMULATION" in journal


def test_capital_illisible_aucun_ordre(tmp_path):
    candles, now = _candles()
    exchange = FakeExchange(candles, bad_capital=True)
    state = default_state()
    result = run_cycle(
        exchange,
        state,
        _cfg(tmp_path),
        dry_run=False,
        now_ms=now,
        sleeper=lambda _delay: None,
        read_attempts=1,
    )
    assert exchange.writes == []
    assert result.exit_code == 1
    assert state["shapes_logged"] is True
    shapes = (tmp_path / "shapes.json").read_text(encoding="utf-8")
    assert "token" not in shapes
    assert "21.7" not in shapes
