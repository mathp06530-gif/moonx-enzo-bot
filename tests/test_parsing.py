"""Refus des formes ambiguës. Pas de valeur inventée."""

from bot.parsing import (
    parse_candles,
    parse_capital,
    parse_min_notional_text,
    parse_positions,
    parse_price,
    parse_stop_orders,
)
from bot.strategy import FOUR_H_MS


def _candle(open_ms, price=100.0):
    return {
        "openTime": open_ms,
        "open": price,
        "high": price + 1,
        "low": price - 1,
        "close": price + 0.2,
    }


def test_capital_balance_plus_pnl():
    parsed = parse_capital(
        {"futures": {"balance": 20, "unrealizedPnl": 1.7, "equity": 21.7, "freeMargin": 21.7}}
    )
    assert parsed.ok
    assert parsed.value.total == 21.7
    assert "balance" in parsed.value.formula
    assert parsed.value.free_margin == 21.7


def test_capital_equity_seul_accepte():
    parsed = parse_capital({"futures": {"equity": 21.7}})
    assert parsed.ok
    assert parsed.value.total == 21.7
    assert "equity" in parsed.value.formula


def test_capital_contredit_refuse():
    parsed = parse_capital({"futures": {"balance": 10, "unrealizedPnl": 0, "equity": 25}})
    assert parsed.ok is False
    assert parsed.value is None


def test_capital_sans_futures_refuse():
    parsed = parse_capital({"spot": {"balance": 21.7}, "note": "pas de futures"})
    assert parsed.ok is False


def test_capital_disponible_unifie_nest_pas_le_capital():
    parsed = parse_capital(
        {
            "futures": {"balance": 10, "unrealizedPnl": 0},
            "unifiedBalance": {"availableFor": {"futures": 50, "spot": 50}},
        }
    )
    assert parsed.ok
    assert parsed.value.total == 10
    assert parsed.value.unified_futures_available == 50


def test_available_for_non_ventile_ne_sert_pas_de_capital():
    parsed = parse_capital(
        {"futures": {"equity": 21.7}, "unifiedBalance": {"availableFor": 21.7}}
    )
    assert parsed.ok
    assert parsed.value.total == 21.7
    assert parsed.value.unified_futures_available is None


def test_bougie_open_time_acceptee_et_time_seul_refuse():
    start = 1_704_067_200_000  # 2023-12-01 00:00 UTC, aligné 4h
    assert start % FOUR_H_MS == 0
    good = parse_candles({"candles": [_candle(start), _candle(start + FOUR_H_MS, 101)]})
    assert good.ok
    assert len(good.value) == 2
    bad = parse_candles({"candles": [{"time": start, "open": 1, "high": 2, "low": 0.5, "close": 1.2}]})
    assert bad.ok is False


def test_tableau_binance_confirme_par_close_time():
    start = 1_704_067_200_000
    row = [start, 10, 12, 9, 11, 100, start + FOUR_H_MS - 1]
    parsed = parse_candles([row, [start + FOUR_H_MS, 11, 13, 10, 12, 80, start + 2 * FOUR_H_MS - 1]])
    assert parsed.ok
    assert parsed.value[0].open_ms == start
    assert parsed.value[0].close == 11


def test_tableau_sans_confirmation_de_cloture_refuse():
    start = 1_704_067_200_000
    parsed = parse_candles([[start, 10, 12, 9, 11, 100]])
    assert parsed.ok is False


def test_espacement_irregulier_refuse():
    start = 1_704_067_200_000
    parsed = parse_candles({"candles": [_candle(start), _candle(start + FOUR_H_MS * 2)]})
    assert parsed.ok is False


def test_position_manuelle_lue_et_position_sans_id_bloque_tout():
    good = parse_positions(
        {
            "positions": [
                {
                    "positionId": "6b1851f9fafe177c9c226c27",
                    "symbol": "BTCUSDT",
                    "side": "long",
                    "entryPrice": 90_000,
                    "margin": 5,
                    "leverage": 3,
                }
            ]
        }
    )
    assert good.ok
    assert good.positions[0].coin == "BTC"
    assert good.positions[0].position_id == "6b1851f9fafe177c9c226c27"
    bad = parse_positions({"positions": [{"symbol": "ETH", "side": "short"}]})
    assert bad.ok is False


def test_marge_calculee_si_notionnel_et_levier_seuls():
    parsed = parse_positions(
        {
            "positions": [
                {
                    "positionId": "abc",
                    "symbol": "ETH",
                    "side": "short",
                    "entryPrice": 3000,
                    "notionalUsdt": 80,
                    "leverage": 8,
                }
            ]
        }
    )
    assert parsed.ok
    assert parsed.margin_unknown is False
    assert parsed.positions[0].margin == 10


def test_prix_contradictoire_refuse():
    assert parse_price({"price": 100, "last": 100}).ok
    assert parse_price({"price": 100, "last": 90}).ok is False
    assert parse_price({"bid": 100}).ok is False


def test_ordres_stop_vides_sont_valides():
    parsed = parse_stop_orders({"orders": []})
    assert parsed.ok
    assert parsed.orders == []


def test_minimum_degen_nest_pas_un_notionnel():
    description = (
        'Supports up to 1000x in "degen" mode (min 5 USDT margin) and cross OR isolated margin.'
    )
    assert parse_min_notional_text(description) is None
    assert parse_min_notional_text("Minimum notional is 10 USDT") == 10
    assert parse_min_notional_text("min notional: 5 USDT et aussi min notional 8 USDT") is None
