"""Clôture 4h et décisions mécaniques."""

from datetime import datetime, timezone

import pytest

from bot.strategy import (
    FOUR_H_MS,
    decide,
    drop_forming_candle,
    is_candle_closed,
    latest_closed_open_ms,
    should_run_strategy,
    stop_is_valid,
    stop_price,
)

HOUR = 60 * 60 * 1000


def _ms(year, month, day, hour):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp() * 1000)


def test_bougie_4h_close_a_heure_pile():
    opened = _ms(2026, 12, 8, 16)
    assert is_candle_closed(opened, _ms(2026, 12, 8, 19)) is False
    assert is_candle_closed(opened, _ms(2026, 12, 8, 20)) is True
    assert opened + FOUR_H_MS == _ms(2026, 12, 8, 20)


def test_on_retire_la_bougie_en_cours():
    opened_12 = _ms(2026, 12, 8, 12)
    opened_16 = _ms(2026, 12, 8, 16)
    now = _ms(2026, 12, 8, 18)
    assert drop_forming_candle([opened_12, opened_16], now) == [opened_12]
    assert latest_closed_open_ms([opened_12, opened_16], now) == opened_12


def test_run_strategie_seulement_sur_nouvelle_bougie_close():
    h12 = _ms(2026, 12, 8, 12)
    h16 = _ms(2026, 12, 8, 16)
    assert should_run_strategy(None, h16) is True
    assert should_run_strategy(h16, h16) is False
    assert should_run_strategy(h12, h16) is True
    assert should_run_strategy(h16, None) is False
    # Cron en retard : on compare à la dernière close, on ne rejoue pas chaque trou.
    assert should_run_strategy(_ms(2026, 12, 8, 8), h16) is True
    assert should_run_strategy(h12, h16, force=True) is True


def test_stop_long_et_short():
    assert stop_price("long", 100, 0.08) == pytest.approx(92)
    assert stop_price("short", 100, 0.08) == pytest.approx(108)
    assert stop_is_valid("long", 100, 92) is True
    assert stop_is_valid("long", 100, 100) is False
    assert stop_is_valid("short", 100, 100) is False
    assert stop_is_valid("long", 100, 0) is False


def test_decisions_de_base():
    assert decide("haussiere", "long", None, False).action == "rien"
    assert decide("baissiere", "short", None, False).action == "rien"
    flip = decide("baissiere", "long", None, False)
    assert flip.action == "retourner"
    assert flip.open_side == "short"
    assert flip.close_side == "long"
    other = decide("haussiere", "short", None, False)
    assert other.action == "retourner" and other.open_side == "long"
    assert decide("haussiere", None, None, False).open_side == "long"
    assert decide("baissiere", None, None, False).open_side == "short"
    assert decide("neutre", None, None, False).action == "rien"
    assert decide("neutre", "long", None, False).action == "rien"


def test_blocage_apres_stop_puis_croisement():
    blocked = decide("haussiere", None, "long", False)
    assert blocked.action == "rien"
    assert "blocage" in blocked.reason
    flipped = decide("baissiere", None, "long", False)
    assert flipped.action == "ouvrir"
    assert flipped.open_side == "short"
    assert flipped.clear_block is True


def test_position_manuelle_ignore_la_crypto():
    decision = decide("baissiere", "long", None, True)
    assert decision.action == "ignorer_manuel"
    assert decision.open_side is None
    assert decision.close_side is None


def test_quatre_heures_en_millisecondes():
    assert FOUR_H_MS == 4 * HOUR
