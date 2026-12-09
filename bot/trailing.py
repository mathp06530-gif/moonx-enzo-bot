"""Stop suiveur : il se resserre, il ne recule jamais."""

from __future__ import annotations

from dataclasses import dataclass

from bot.parsing import round_price
from bot.safety_check import prices_match

MIN_IMPROVEMENT = 0.001


def best_close(side: str, entry: float, closes: list[float], remembered: float | None = None) -> float:
    """Short : plus basse clôture. Long : plus haute. L'entrée est le point de départ."""
    values = [float(entry)]
    values.extend(float(price) for price in closes if price and price > 0)
    if remembered is not None and remembered > 0:
        values.append(float(remembered))
    if side == "short":
        return min(values)
    if side == "long":
        return max(values)
    raise ValueError(f"sens inconnu : {side}")


def candidate_stop(side: str, best: float, atr: float) -> float:
    """Short : meilleure clôture + 4 × ATR. Long : meilleure clôture − 4 × ATR."""
    if side == "short":
        return best + 4.0 * atr
    if side == "long":
        return best - 4.0 * atr
    raise ValueError(f"sens inconnu : {side}")


def tightened(side: str, current: float, candidate: float) -> float:
    """Short : on ne relève jamais le stop. Long : on ne le baisse jamais."""
    if side == "short":
        return min(current, candidate)
    if side == "long":
        return max(current, candidate)
    raise ValueError(f"sens inconnu : {side}")


def improves(side: str, current: float, proposed: float, min_rel: float = MIN_IMPROVEMENT) -> bool:
    """Vrai si le nouveau stop est plus serré d'au moins min_rel (0,1 % par défaut)."""
    if current <= 0 or proposed <= 0:
        return False
    if side == "short":
        return proposed < current and (current - proposed) / current >= min_rel - 1e-12
    if side == "long":
        return proposed > current and (proposed - current) / current >= min_rel - 1e-12
    return False


def is_farther(side: str, price: float, reference: float) -> bool:
    """Un stop plus éloigné protège moins : plus haut pour un short, plus bas pour un long."""
    if prices_match(reference, price):
        return False
    if side == "short":
        return price > reference
    if side == "long":
        return price < reference
    return True


@dataclass(frozen=True)
class TrailPlan:
    best: float
    current_sl: float
    proposed_sl: float | None


def plan_trail(
    side: str,
    entry: float,
    current_sl: float,
    atr: float,
    closes: list[float],
    remembered: float | None = None,
) -> TrailPlan:
    best = best_close(side, entry, closes, remembered)
    if not (atr > 0 and best > 0 and current_sl > 0):
        return TrailPlan(best, current_sl, None)
    raw = tightened(side, current_sl, candidate_stop(side, best, atr))
    if raw <= 0:
        return TrailPlan(best, current_sl, None)
    proposed = round_price(raw)
    if not improves(side, current_sl, proposed):
        return TrailPlan(best, current_sl, None)
    return TrailPlan(best, current_sl, proposed)


def safety_action(side: str, recorded_sl: float, observed: list[float]) -> str:
    """ok : rien. adopt : le stop en place est plus serré, on le note sans l'élargir.
    replace : il manque ou il est plus éloigné, on renvoie le SL suivi.
    ambiguous : plusieurs stops, on n'en ajoute pas un autre.
    """
    if recorded_sl <= 0:
        return "ambiguous"
    if not observed:
        return "replace"
    if len(observed) > 1:
        return "ambiguous"
    price = observed[0]
    if prices_match(recorded_sl, price):
        return "ok"
    if is_farther(side, price, recorded_sl):
        return "replace"
    return "adopt"


def kept_stop(current_sl: float, new_sl: float, sent: bool, confirmed: bool) -> float:
    """Si l'envoi ou la vérification échoue, l'ancien stop reste celui de l'état."""
    if sent and confirmed:
        return new_sl
    return current_sl
