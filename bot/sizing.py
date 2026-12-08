"""Levier, notionnel et règles petit capital. R est plafonné à 3 %."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

MAX_RISK = 0.03
MIN_NOTIONAL_PREFER_SKIP = 10.0

DecisionLabel = Literal[
    "Normal",
    "Arrondi au minimum",
    "Réduit : marge",
    "Sauté : minimum",
    "Sauté : marge",
    "Sauté : minimum illisible",
    "Sauté : risque",
]


@dataclass(frozen=True)
class SizingResult:
    action: Literal["open", "skip"]
    decision: DecisionLabel
    target_notional: float | None
    notional: float | None
    margin: float | None
    leverage: int | None
    risk_usdt: float | None
    min_notional: float | None
    risk_fraction_applied: float | None
    detail: str


def leverage_for_distance(distance: float) -> int:
    """L = plancher de 1 / (1,5 × D + 0,005), borné entre 1x et 20x.

    `distance` est une fraction (0,075 pour 7,5 %), pas un pourcentage.
    """
    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("distance de stop D invalide")
    raw = 1.0 / (1.5 * distance + 0.005)
    leverage = math.floor(raw + 1e-9)
    if leverage < 1:
        return 1
    if leverage > 20:
        return 20
    return leverage


def size_position(
    capital: float,
    risk_fraction: float,
    distance: float,
    min_notional: float | None,
    margin_budget: float,
) -> SizingResult:
    """Calcule la taille. Ne devine jamais le minimum : s'il est absent, le trade est sauté."""
    if not math.isfinite(capital) or capital <= 0:
        return _skip("Sauté : risque", None, None, "capital futures illisible ou nul", None, None)
    if not math.isfinite(risk_fraction) or risk_fraction <= 0:
        return _skip("Sauté : risque", None, None, "risque par trade illisible", None, None)
    if not math.isfinite(distance) or distance <= 0:
        return _skip("Sauté : risque", None, None, "distance de stop D illisible ou nulle", None, None)
    if not math.isfinite(margin_budget):
        return _skip("Sauté : marge", None, None, "budget de marge illisible", None, None)

    applied_risk = min(risk_fraction, MAX_RISK)
    try:
        leverage = leverage_for_distance(distance)
    except ValueError as exc:
        return _skip("Sauté : risque", None, None, str(exc), None, applied_risk)

    target = capital * applied_risk / distance
    if min_notional is None:
        return _skip(
            "Sauté : minimum illisible",
            target,
            leverage,
            "minimum de notionnel inconnu : pas de valeur par défaut, trade sauté",
            None,
            applied_risk,
        )
    if not math.isfinite(min_notional) or min_notional <= 0:
        return _skip(
            "Sauté : minimum illisible",
            target,
            leverage,
            "minimum de notionnel illisible",
            None,
            applied_risk,
        )

    if target + 1e-9 >= min_notional:
        notional = target
        decision: DecisionLabel = "Normal"
        detail = "notionnel cible au-dessus du minimum"
    elif min_notional >= MIN_NOTIONAL_PREFER_SKIP:
        return _skip(
            "Sauté : minimum",
            target,
            leverage,
            (
                f"minimum {min_notional:.2f} USDT ≥ 10 : on saute plutôt que d'arrondir "
                "(arrondir un minimum élevé a fait chuter le compte en backtest)"
            ),
            min_notional,
            applied_risk,
        )
    elif min_notional * distance <= 1.5 * applied_risk * capital + 1e-12:
        notional = min_notional
        decision = "Arrondi au minimum"
        detail = "arrondi au minimum car min × D ≤ 1,5 × R × capital"
    else:
        return _skip(
            "Sauté : minimum",
            target,
            leverage,
            "min × D dépasse 1,5 × R × capital",
            min_notional,
            applied_risk,
        )

    margin = notional / leverage
    if margin > margin_budget + 1e-9:
        reduced_margin = margin_budget
        reduced_notional = reduced_margin * leverage
        if reduced_margin <= 0 or reduced_notional + 1e-9 < min_notional:
            return _skip(
                "Sauté : marge",
                target,
                leverage,
                "marge disponible insuffisante pour tenir le minimum",
                min_notional,
                applied_risk,
            )
        notional = reduced_notional
        margin = reduced_margin
        decision = "Réduit : marge"
        detail = "taille réduite au budget de marge (80 % du capital, marge libre)"

    return SizingResult(
        action="open",
        decision=decision,
        target_notional=target,
        notional=notional,
        margin=margin,
        leverage=leverage,
        risk_usdt=notional * distance,
        min_notional=min_notional,
        risk_fraction_applied=applied_risk,
        detail=detail,
    )


def _skip(
    decision: DecisionLabel,
    target: float | None,
    leverage: int | None,
    detail: str,
    min_notional: float | None,
    risk: float | None,
) -> SizingResult:
    return SizingResult(
        action="skip",
        decision=decision,
        target_notional=target,
        notional=None,
        margin=None,
        leverage=leverage,
        risk_usdt=None,
        min_notional=min_notional,
        risk_fraction_applied=risk,
        detail=detail,
    )
