"""EMA classique (alpha = 2/(n+1), amorce SMA) et ATR de Wilder."""

from __future__ import annotations

import math


def ema_series(values: list[float], period: int) -> list[float | None]:
    """Série EMA alignée sur `values`. Les `period - 1` premières valeurs sont absentes.

    La première valeur publiée est la moyenne simple des `period` premiers cours,
    puis EMA_t = alpha * cours_t + (1 - alpha) * EMA_{t-1}, alpha = 2/(n+1).
    """
    if period < 1:
        raise ValueError("période EMA invalide")
    if len(values) < period:
        raise ValueError(f"pas assez de cours pour EMA({period}) : {len(values)}")
    if any(not math.isfinite(v) for v in values):
        raise ValueError("cours non fini dans la série EMA")
    alpha = 2.0 / (period + 1)
    series: list[float | None] = [None] * (period - 1)
    seed = sum(values[:period]) / period
    series.append(seed)
    previous = seed
    for price in values[period:]:
        previous = alpha * price + (1.0 - alpha) * previous
        series.append(previous)
    return series


def ema_last(values: list[float], period: int) -> float:
    series = ema_series(values, period)
    last = series[-1]
    if last is None:
        raise ValueError("EMA indisponible")
    return last


def true_ranges(highs: list[float], lows: list[float], closes: list[float]) -> list[float]:
    if not (len(highs) == len(lows) == len(closes)):
        raise ValueError("high, low et close n'ont pas la même longueur")
    if len(closes) < 2:
        raise ValueError("pas assez de bougies pour le true range")
    ranges: list[float] = []
    for i in range(1, len(closes)):
        true_range = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        ranges.append(true_range)
    return ranges


def atr_wilder(highs: list[float], lows: list[float], closes: list[float], period: int = 20) -> float:
    """ATR de Wilder : première valeur = moyenne des `period` premiers true ranges,
    puis ATR_t = (ATR_{t-1} * (n-1) + TR_t) / n.
    """
    if period < 1:
        raise ValueError("période ATR invalide")
    ranges = true_ranges(highs, lows, closes)
    if len(ranges) < period:
        raise ValueError(f"pas assez de true ranges pour ATR({period})")
    atr = sum(ranges[:period]) / period
    for true_range in ranges[period:]:
        atr = (atr * (period - 1) + true_range) / period
    if not math.isfinite(atr) or atr < 0:
        raise ValueError("ATR non valide")
    return atr
