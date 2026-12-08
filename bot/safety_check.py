"""Contrôle du stop-loss des positions ouvertes par le bot, et rien d'autre."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

# Écart accepté entre le prix enregistré et celui lu chez MoonX (arrondi d'échange).
SL_MATCH_REL_TOL = 0.001
# Écart accepté pour dire qu'une sortie s'est faite au stop (glissement).
STOP_EXIT_REL_TOL = 0.005


def prices_match(expected: float, observed: float, rel_tol: float = SL_MATCH_REL_TOL) -> bool:
    if not math.isfinite(expected) or not math.isfinite(observed):
        return False
    if expected <= 0 or observed <= 0:
        return False
    return abs(expected - observed) / expected <= rel_tol


@dataclass(frozen=True)
class SafetyAssessment:
    status: Literal["ok", "missing", "mismatch", "unknown"]
    observed: float | None
    message: str


def assess_stop(
    recorded_sl: float,
    position_sl: float | None,
    order_sls: list[float],
    orders_readable: bool,
) -> SafetyAssessment:
    """Décide si le stop enregistré est bien en place.

    Si la liste d'ordres est illisible et que la position ne porte pas de prix,
    on ne sait pas : on ne repose rien (on pourrait doubler un stop déjà là).
    """
    if not math.isfinite(recorded_sl) or recorded_sl <= 0:
        return SafetyAssessment("unknown", None, "prix de stop enregistré illisible")

    candidates: list[float] = []
    if position_sl is not None and math.isfinite(position_sl) and position_sl > 0:
        candidates.append(position_sl)
    for price in order_sls:
        if math.isfinite(price) and price > 0:
            candidates.append(price)

    if any(prices_match(recorded_sl, price) for price in candidates):
        return SafetyAssessment("ok", recorded_sl, "stop confirmé au prix enregistré")

    if not orders_readable and position_sl is None:
        return SafetyAssessment(
            "unknown",
            None,
            "liste des stops illisible et aucun prix sur la position : stop non modifié",
        )

    if not candidates:
        return SafetyAssessment("missing", None, "aucun stop-loss actif trouvé")

    return SafetyAssessment(
        "mismatch",
        candidates[0],
        "stop-loss présent mais à un prix différent de celui enregistré",
    )


def exit_was_stop(
    side: str,
    exit_price: float | None,
    sl_price: float | None,
    status: str | None,
) -> bool | None:
    """True si la sortie est au stop, False sinon, None si on ne peut pas trancher."""
    if status is not None and status.lower() in {"liquidated", "liquidation", "liquidée"}:
        return True
    if exit_price is None or sl_price is None:
        return None
    if not math.isfinite(exit_price) or not math.isfinite(sl_price) or sl_price <= 0:
        return None
    if side == "long" and exit_price <= sl_price * (1.0 + STOP_EXIT_REL_TOL):
        return True
    if side == "short" and exit_price >= sl_price * (1.0 - STOP_EXIT_REL_TOL):
        return True
    if prices_match(sl_price, exit_price, STOP_EXIT_REL_TOL):
        return True
    return False
