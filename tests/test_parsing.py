"""Refus des formes ambiguës. Pas de valeur inventée."""

from datetime import datetime, timezone

import pytest

from bot.parsing import (
    parse_candles,
    parse_capital,
    parse_min_notional_text,
    parse_positions,
    parse_price,
    parse_stop_orders,
)
from bot.strategy import FOUR_H_MS, drop_forming_candle, latest_closed_open_ms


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


# Réponse réelle du compte propriétaire, lue en décembre 2026.
OWNER_ACCOUNT = {
    "spotBalances": {"USDT": 17.948235},
    "futuresBalances": {"LOCKED_MARGIN": 0},
    "forexWallet": {
        "balance": 0,
        "equity": 0,
        "margin": 0,
        "freeMargin": 0,
        "marginLevel": 0,
        "transferableBalance": 0,
        "minRequiredBalance": 0,
    },
    "unifiedBalance": {
        "enabled": True,
        "total": 17.9482,
        "availableFor": {"spot": 17.9482, "futures": 17.9482, "forex": 17.9482},
        "note": (
            "This account uses the Unified Balance: one USDT balance across spot, "
            "futures and forex. The open_* tools move what an order needs into its "
            "wallet automatically — size orders against availableFor."
        ),
    },
}


def test_compte_proprietaire_solde_unifie_sans_position():
    positions = parse_positions([])
    assert positions.ok is True
    assert positions.positions == []
    assert positions.margin_unknown is False
    parsed = parse_capital(OWNER_ACCOUNT, positions.positions)
    assert parsed.ok is True
    assert parsed.value.total == pytest.approx(17.9482)
    assert parsed.value.free_margin == pytest.approx(17.9482)
    assert parsed.value.unified_futures_available == pytest.approx(17.9482)
    assert parsed.value.components["locked_margin"] == 0
    assert parsed.value.components["locked_margin_added"] == 0
    assert parsed.value.components["unrealized_pnl"] == 0
    assert "non ajouté" in parsed.value.formula
    # spotBalances n'est pas additionné au total unifié.
    assert parsed.value.total == pytest.approx(17.9482)


def test_pnl_latent_ajoute_au_total_unifie():
    positions = parse_positions(
        [
            {
                "positionId": "eth-1",
                "symbol": "ETH",
                "side": "long",
                "entryPrice": 3000,
                "margin": 2,
                "leverage": 5,
                "unrealizedPnl": 1.25,
            }
        ]
    )
    assert positions.ok
    assert positions.positions[0].unrealized_pnl == pytest.approx(1.25)
    parsed = parse_capital(OWNER_ACCOUNT, positions.positions)
    assert parsed.ok
    assert parsed.value.total == pytest.approx(17.9482 + 1.25)


def test_locked_margin_ajoute_seulement_s_il_est_hors_du_total():
    excluded = {
        **OWNER_ACCOUNT,
        "futuresBalances": {"LOCKED_MARGIN": 5},
        "unifiedBalance": {
            **OWNER_ACCOUNT["unifiedBalance"],
            "total": 15,
            "availableFor": {"spot": 15, "futures": 15, "forex": 15},
        },
    }
    parsed = parse_capital(excluded, [])
    assert parsed.ok
    assert parsed.value.components["locked_margin_added"] == 5
    assert parsed.value.total == pytest.approx(20)

    included = {
        **OWNER_ACCOUNT,
        "futuresBalances": {"LOCKED_MARGIN": 5},
        "unifiedBalance": {
            **OWNER_ACCOUNT["unifiedBalance"],
            "total": 20,
            "availableFor": {"spot": 15, "futures": 15, "forex": 15},
        },
    }
    parsed = parse_capital(included, [])
    assert parsed.ok
    assert parsed.value.components["locked_margin_added"] == 0
    assert parsed.value.total == pytest.approx(20)


def test_locked_margin_ambigu_refuse_le_capital():
    ambiguous = {
        **OWNER_ACCOUNT,
        "futuresBalances": {"LOCKED_MARGIN": 5},
        "unifiedBalance": {
            **OWNER_ACCOUNT["unifiedBalance"],
            "total": 18,
            "availableFor": {"spot": 12, "futures": 12, "forex": 12},
        },
    }
    parsed = parse_capital(ambiguous, [])
    assert parsed.ok is False


def test_pnl_latent_manquant_ne_vaut_pas_zero():
    positions = parse_positions(
        [
            {
                "positionId": "eth-1",
                "symbol": "ETH",
                "side": "long",
                "entryPrice": 3000,
                "margin": 2,
                "leverage": 5,
            }
        ]
    )
    assert positions.ok
    assert positions.positions[0].unrealized_pnl is None
    parsed = parse_capital(OWNER_ACCOUNT, positions.positions)
    assert parsed.ok is False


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


def test_bougie_open_time_acceptee_et_timestamp_seul_refuse():
    start = 1_704_067_200_000  # 2023-12-01 00:00 UTC, aligné 4h
    assert start % FOUR_H_MS == 0
    good = parse_candles({"candles": [_candle(start), _candle(start + FOUR_H_MS, 101)]})
    assert good.ok
    assert len(good.value) == 2
    accepted = parse_candles(
        {"candles": [{"time": start, "open": 10, "high": 12, "low": 9, "close": 11, "volume": 1}]}
    )
    assert accepted.ok
    assert accepted.value[0].open_ms == start
    refused = parse_candles(
        {"candles": [{"timestamp": start, "open": 10, "high": 12, "low": 9, "close": 11}]}
    )
    assert refused.ok is False
    off_grid = parse_candles(
        {"candles": [{"time": start + 60_000, "open": 10, "high": 12, "low": 9, "close": 11}]}
    )
    assert off_grid.ok is False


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


# Réponse réelle get_candles BTC 4h, 8 décembre 2026. `time` = ouverture en ms.
BTC_CANDLES_4H = {
    "symbol": "BTC",
    "interval": "4h",
    "market": "crypto",
    "count": 3,
    "candles": [
        {
            "time": 1796731200000,
            "open": 47874.96,
            "high": 48168,
            "low": 46364.38,
            "close": 46371.88,
            "volume": 6278.61952,
        },
        {
            "time": 1796745600000,
            "open": 46371.89,
            "high": 47888.26,
            "low": 46191.05,
            "close": 47684.17,
            "volume": 5810.26298,
        },
        {
            "time": 1796760000000,
            "open": 47684.18,
            "high": 47874.08,
            "low": 47620.85,
            "close": 47692.66,
            "volume": 453.76578,
        },
    ],
}


def test_bougies_btc_reelles_time_est_louverture():
    parsed = parse_candles(BTC_CANDLES_4H)
    assert parsed.ok
    assert [candle.open_ms for candle in parsed.value] == [
        1796731200000,
        1796745600000,
        1796760000000,
    ]
    assert parsed.value[0].close == pytest.approx(46371.88)
    assert datetime.fromtimestamp(1796731200000 / 1000, tz=timezone.utc) == datetime(
        2026, 12, 8, 12, tzinfo=timezone.utc
    )
    assert datetime.fromtimestamp(1796760000000 / 1000, tz=timezone.utc) == datetime(
        2026, 12, 8, 20, tzinfo=timezone.utc
    )
    # Passage réel 20:33 UTC : la bougie de 20:00 est encore ouverte.
    now = int(datetime(2026, 12, 8, 20, 33, tzinfo=timezone.utc).timestamp() * 1000)
    opens = [candle.open_ms for candle in parsed.value]
    assert drop_forming_candle(opens, now) == [1796731200000, 1796745600000]
    assert latest_closed_open_ms(opens, now) == 1796745600000


def test_stops_reels_trigger_price_et_statuts_inactifs():
    payload = [
        {
            "_id": "sl-actif",
            "positionId": "pos-btc",
            "memberId": "membre",
            "type": "stop_loss",
            "triggerPrice": 90000.5,
            "orderType": "market",
            "limitPrice": None,
            "percentage": 100,
            "status": "active",
            "createdAt": "2026-12-08T12:00:00Z",
        },
        {
            "_id": "tp-actif",
            "positionId": "pos-btc",
            "memberId": "membre",
            "type": "take_profit",
            "triggerPrice": 120000,
            "orderType": "market",
            "limitPrice": None,
            "percentage": 100,
            "status": "active",
            "createdAt": "2026-12-08T12:00:00Z",
        },
        {
            "_id": "sl-via-order-type",
            "positionId": "pos-eth",
            "memberId": "membre",
            "type": "market",
            "triggerPrice": 3000.25,
            "orderType": "stop_loss",
            "limitPrice": None,
            "percentage": 100,
            "status": "active",
            "createdAt": "2026-12-08T16:00:00Z",
        },
        {
            "_id": "sl-annule",
            "positionId": "pos-sol",
            "memberId": "membre",
            "type": "stop_loss",
            "triggerPrice": 10,
            "orderType": "market",
            "limitPrice": None,
            "percentage": 100,
            "status": "cancelled",
            "createdAt": "2026-12-01T00:00:00Z",
        },
        {
            "_id": "sl-filled",
            "positionId": "pos-doge",
            "memberId": "membre",
            "type": "sl",
            "triggerPrice": 0.1,
            "orderType": "stop_market",
            "limitPrice": None,
            "percentage": 100,
            "status": "filled",
            "createdAt": "2026-12-01T00:00:00Z",
        },
    ]
    parsed = parse_stop_orders(payload)
    assert parsed.ok
    assert [(order.position_id, order.stop_loss) for order in parsed.orders] == [
        ("pos-btc", 90000.5),
        ("pos-eth", 3000.25),
    ]
