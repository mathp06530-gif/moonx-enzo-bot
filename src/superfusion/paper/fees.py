"""MoonX taker fee model: 0.14% round-trip, 0.07% per leg."""

from __future__ import annotations

from superfusion.constants import FEE_RT_1X, FEE_RT_2X


def round_trip_fee(stress: int = 1) -> float:
    if stress == 2:
        return FEE_RT_2X
    if stress != 1:
        raise ValueError("fee stress must be 1 or 2")
    return FEE_RT_1X


def half_fee(fee_rt: float) -> float:
    return float(fee_rt) / 2.0


def leg_fee(notional: float, fee_rt: float, impact_rate: float = 0.0) -> float:
    return abs(float(notional)) * (half_fee(fee_rt) + float(impact_rate))


def funding_pnl(direction: int, notional: float, funding_rate: float) -> float:
    """Positive funding rate: longs pay, shorts receive."""
    return -float(direction) * float(notional) * float(funding_rate)
