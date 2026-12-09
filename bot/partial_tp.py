"""Take-profit partiel : 50 % à 1 × ATR(20), puis stop au prix d'entrée."""

from __future__ import annotations

from bot.parsing import round_price
from bot.safety_check import prices_match
from bot.trailing import tightened

HALF = 0.5


def partial_tp_price(side: str, entry: float, atr: float) -> float | None:
    """Short : entrée − ATR. Long : entrée + ATR. Prix arrondi pour l'envoi."""
    if entry <= 0 or atr <= 0:
        return None
    if side == "short":
        raw = entry - atr
    elif side == "long":
        raw = entry + atr
    else:
        return None
    if raw <= 0:
        return None
    return round_price(raw)


def half_clears_minimum(notional: float | None, minimum: float | None) -> bool:
    """50 % du notionnel doit atteindre le minimum d'ordre de la crypto."""
    if notional is None or minimum is None:
        return False
    if notional <= 0 or minimum <= 0:
        return False
    return notional * HALF + 1e-9 >= minimum


def price_passed_tp(side: str, price: float, tp: float) -> bool:
    if side == "short":
        return price <= tp
    if side == "long":
        return price >= tp
    return True


def breakeven_stop(side: str, current_sl: float, entry: float) -> float | None:
    """Prix d'entrée seulement s'il serre le stop. Jamais un stop plus lâche."""
    if current_sl <= 0 or entry <= 0:
        return None
    proposed = round_price(tightened(side, current_sl, entry))
    if proposed <= 0 or prices_match(current_sl, proposed):
        return None
    if side == "short" and proposed < current_sl:
        return proposed
    if side == "long" and proposed > current_sl:
        return proposed
    return None


def size_roughly_halved(tracked_notional: float | None, live_notional: float | None) -> bool:
    if not tracked_notional or not live_notional or tracked_notional <= 0:
        return False
    ratio = live_notional / tracked_notional
    return 0.35 <= ratio <= 0.65
