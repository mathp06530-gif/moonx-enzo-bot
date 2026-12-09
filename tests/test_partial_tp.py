"""Take-profit de 50 % à 1 ATR, puis seuil de rentabilité sans relâcher le stop."""

import pytest

from bot.mcp_client import MoonXError, guard_write
from bot.partial_tp import (
    breakeven_stop,
    half_clears_minimum,
    partial_tp_price,
    price_passed_tp,
    size_roughly_halved,
)


def test_prix_tp_short_et_long():
    assert partial_tp_price("short", 100, 4) == pytest.approx(96)
    assert partial_tp_price("long", 100, 4) == pytest.approx(104)
    assert partial_tp_price("short", 100, 0) is None


def test_moitie_sous_le_minimum():
    assert half_clears_minimum(5, 5) is False
    assert half_clears_minimum(10, 5) is True
    assert half_clears_minimum(None, 5) is False


def test_cours_deja_passe_et_seuil_plus_serre():
    assert price_passed_tp("short", 90, 96) is True
    assert price_passed_tp("short", 98, 96) is False
    assert price_passed_tp("long", 110, 104) is True
    # Short : l'entrée est sous le stop, donc plus serrée.
    assert breakeven_stop("short", 110, 100) == pytest.approx(100)
    # Déjà plus serré que l'entrée : on ne recule pas.
    assert breakeven_stop("short", 95, 100) is None
    assert breakeven_stop("long", 90, 100) == pytest.approx(100)
    assert breakeven_stop("long", 105, 100) is None


def test_taille_environ_moitie():
    assert size_roughly_halved(10, 5) is True
    assert size_roughly_halved(10, 9) is False
    assert size_roughly_halved(5, 5) is False


def test_garde_le_stop_quand_on_pose_le_tp():
    guard_write(
        "set_futures_tp_sl",
        {
            "positionId": "abc",
            "stopLossPrice": 110,
            "takeProfitPrice": 96,
            "takeProfitCloseFraction": 50,
        },
    )
    with pytest.raises(MoonXError):
        guard_write(
            "set_futures_tp_sl",
            {"positionId": "abc", "takeProfitPrice": 96, "takeProfitCloseFraction": 50},
        )
    with pytest.raises(MoonXError):
        guard_write(
            "set_futures_tp_sl",
            {
                "positionId": "abc",
                "stopLossPrice": 110,
                "takeProfitPrice": 96,
                "takeProfitCloseFraction": 100,
            },
        )
