"""Règles mécaniques ENZO TREND et détection de la bougie 4h clôturée."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FOUR_H_MS = 4 * 60 * 60 * 1000

Trend = Literal["haussiere", "baissiere", "neutre"]
ActionName = Literal["rien", "ouvrir", "retourner", "ignorer_manuel"]


def is_candle_closed(open_ms: int, now_ms: int) -> bool:
    """Une bougie 4h est clôturée quand heure d'ouverture + 4h ≤ maintenant."""
    return open_ms + FOUR_H_MS <= now_ms


def drop_forming_candle(open_times_ms: list[int], now_ms: int) -> list[int]:
    return [ts for ts in open_times_ms if is_candle_closed(ts, now_ms)]


def latest_closed_open_ms(open_times_ms: list[int], now_ms: int) -> int | None:
    closed = drop_forming_candle(open_times_ms, now_ms)
    if not closed:
        return None
    return max(closed)


def should_run_strategy(
    last_processed_open_ms: int | None,
    latest_closed_open_ms_value: int | None,
    force: bool = False,
) -> bool:
    """Vrai seulement si une bougie 4h nouvelle s'est clôturée depuis le dernier run.

    Un cron en retard compare l'horodatage mémorisé à la dernière bougie close,
    donc une seule analyse rattrape le retard (pas de rejeu de chaque trou).
    """
    if latest_closed_open_ms_value is None:
        return False
    if force:
        return True
    if last_processed_open_ms is None:
        return True
    return latest_closed_open_ms_value > last_processed_open_ms


def trend_from_emas(ema50: float, ema200: float) -> Trend:
    if ema50 > ema200:
        return "haussiere"
    if ema50 < ema200:
        return "baissiere"
    return "neutre"


def side_for_trend(trend: Trend) -> Literal["long", "short"] | None:
    if trend == "haussiere":
        return "long"
    if trend == "baissiere":
        return "short"
    return None


def stop_price(side: str, entry: float, distance: float) -> float:
    """Long : entrée × (1 − D). Short : entrée × (1 + D)."""
    if entry <= 0 or distance <= 0:
        raise ValueError("entrée ou D invalide pour le stop")
    if side == "long":
        price = entry * (1.0 - distance)
    elif side == "short":
        price = entry * (1.0 + distance)
    else:
        raise ValueError(f"sens inconnu : {side}")
    if price <= 0:
        raise ValueError("stop-loss nul ou négatif")
    return price


def stop_is_valid(side: str, entry: float, stop: float) -> bool:
    """Un ordre sans stop strictement du bon côté de l'entrée n'est jamais envoyé."""
    if entry <= 0 or stop <= 0:
        return False
    if side == "long":
        return stop < entry
    if side == "short":
        return stop > entry
    return False


@dataclass(frozen=True)
class Decision:
    action: ActionName
    open_side: Literal["long", "short"] | None
    close_side: Literal["long", "short"] | None
    clear_block: bool
    reason: str


def decide(
    trend: Trend,
    position_side: Literal["long", "short"] | None,
    blocked_side: Literal["long", "short"] | None,
    manual: bool,
) -> Decision:
    """Logique A/B/C/D et blocage après stop. Zéro discrétion."""
    if manual:
        return Decision("ignorer_manuel", None, None, False, "position manuelle : crypto ignorée")
    if position_side == "long" and trend == "baissiere":
        return Decision("retourner", "short", "long", False, "inversion long vers short")
    if position_side == "short" and trend == "haussiere":
        return Decision("retourner", "long", "short", False, "inversion short vers long")
    if position_side is not None:
        return Decision("rien", None, None, False, "position déjà dans le sens de la tendance, stop inchangé")
    desired = side_for_trend(trend)
    if desired is None:
        return Decision("rien", None, None, False, "EMA50 = EMA200, pas de nouvelle position")
    if blocked_side == desired:
        return Decision("rien", None, None, False, "blocage après stop : même sens interdit")
    clear = blocked_side is not None and blocked_side != desired
    return Decision("ouvrir", desired, None, clear, "ouverture dans le sens de la tendance")
