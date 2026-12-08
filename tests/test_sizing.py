"""Formule de levier et règles de notionnel, y compris les exemples du cahier des charges."""

import math

import pytest

from bot.sizing import leverage_for_distance, size_position


def test_levier_exemple_7_5_pourcent():
    assert leverage_for_distance(0.075) == 8


def test_levier_exemple_8_pourcent():
    assert leverage_for_distance(0.08) == 8


def test_levier_borne_basse_et_haute():
    assert leverage_for_distance(1.0) == 1
    assert leverage_for_distance(0.001) == 20


def test_levier_est_un_plancher():
    # 1 / (1,5 * 0,075 + 0,005) = 8,51 → plancher 8, pas un arrondi classique.
    raw = 1 / (1.5 * 0.075 + 0.005)
    assert raw == pytest.approx(8.5106, rel=1e-3)
    assert leverage_for_distance(0.075) == math.floor(raw)


def test_exemple_capital_1000_risque_1_pourcent():
    result = size_position(1000, 0.01, 0.08, min_notional=5, margin_budget=10_000)
    assert result.action == "open"
    assert result.decision == "Normal"
    assert result.target_notional == pytest.approx(125)
    assert result.notional == pytest.approx(125)
    assert result.leverage == 8
    assert result.margin == pytest.approx(15.625)
    assert result.risk_usdt == pytest.approx(10)


def test_petit_capital_booster_minimum_5():
    # 21,7 × 0,03 / 0,08 = 8,1375. Minimum 5 : on ouvre le notionnel cible.
    result = size_position(21.7, 0.03, 0.08, min_notional=5, margin_budget=100)
    assert result.action == "open"
    assert result.decision == "Normal"
    assert result.target_notional == pytest.approx(21.7 * 0.03 / 0.08)
    assert result.notional == pytest.approx(8.1375)
    assert result.leverage == 8


def test_minimum_10_inegalite_vraie_mais_on_saute():
    # 10 × 0,08 = 0,80 ≤ 1,5 × 0,03 × 21,7 ≈ 0,9765, l'inégalité autoriserait l'arrondi.
    # Minimum ≥ 10 : on saute quand même.
    capital, risk, distance, minimum = 21.7, 0.03, 0.08, 10
    assert minimum * distance <= 1.5 * risk * capital
    result = size_position(capital, risk, distance, minimum, margin_budget=100)
    assert result.action == "skip"
    assert result.decision == "Sauté : minimum"


def test_arrondi_si_minimum_sous_10_et_inegalite_ok():
    # Cible = 21,7 × 0,03 / 0,12 = 5,425. Minimum 6.
    # 6 × 0,12 = 0,72 ≤ 1,5 × 0,03 × 21,7 ≈ 0,9765.
    result = size_position(21.7, 0.03, 0.12, min_notional=6, margin_budget=100)
    assert result.action == "open"
    assert result.decision == "Arrondi au minimum"
    assert result.notional == pytest.approx(6)
    assert result.leverage == leverage_for_distance(0.12)


def test_saute_si_inegalite_depasse():
    # Minimum 9, D = 12 %. 9 × 0,12 = 1,08 > 0,9765.
    result = size_position(21.7, 0.03, 0.12, min_notional=9, margin_budget=100)
    assert result.action == "skip"
    assert result.decision == "Sauté : minimum"


def test_exemple_d_12_pourcent_minimum_10_saute():
    # 10 × 0,12 = 1,20 > 0,98. Et le minimum est ≥ 10.
    result = size_position(21.7, 0.03, 0.12, min_notional=10, margin_budget=100)
    assert result.decision == "Sauté : minimum"


def test_minimum_inconnu_ne_devine_pas_5():
    result = size_position(21.7, 0.03, 0.08, min_notional=None, margin_budget=100)
    assert result.action == "skip"
    assert result.decision == "Sauté : minimum illisible"
    assert result.notional is None


def test_reduction_puis_saut_de_marge():
    # Marge cible ≈ 1,017. Budget 0,50 → notionnel réduit 4 < minimum 5 → sauté.
    tight = size_position(21.7, 0.03, 0.08, min_notional=5, margin_budget=0.50)
    assert tight.decision == "Sauté : marge"
    # Budget 1,00 → notionnel 8, encore au-dessus de 5.
    reduced = size_position(21.7, 0.03, 0.08, min_notional=5, margin_budget=1.0)
    assert reduced.action == "open"
    assert reduced.decision == "Réduit : marge"
    assert reduced.notional == pytest.approx(8.0)
    assert reduced.margin == pytest.approx(1.0)


def test_risque_plafonne_a_3_pourcent():
    capped = size_position(1000, 0.05, 0.08, min_notional=5, margin_budget=10_000)
    normal = size_position(1000, 0.03, 0.08, min_notional=5, margin_budget=10_000)
    assert capped.risk_fraction_applied == pytest.approx(0.03)
    assert capped.target_notional == pytest.approx(normal.target_notional)
