"""Isolated-margin stop and liquidation math on 4H High/Low."""

from __future__ import annotations

from superfusion.constants import LIQ_EQUITY_FRAC


def resolve_v4_sl_lev_scaled(l_cap: float, atr_pct: float) -> tuple[float, float]:
    """Exact L5 for l_cap <= 5.0; scaled ceiling when L_mult > 1."""
    atr = float(atr_pct) if atr_pct == atr_pct and atr_pct > 0 else 0.04
    if l_cap <= 5.0 + 1e-9:
        sl_pct = float(min(0.25, max(0.12, 4.5 * atr)))
        lev = min(float(l_cap), 0.80 / sl_pct)
        return sl_pct, lev
    sl_max_safe = 0.80 / float(l_cap)
    sl_pct = float(min(sl_max_safe, max(0.08, 4.5 * atr)))
    lev = min(float(l_cap), 0.80 / sl_pct)
    return sl_pct, lev


def resolve_btc_hedge_sl_lev(l_cap: float, btc_atr_pct: float) -> tuple[float, float]:
    """BTC hedge leg uses the same isolated-margin ATR stop/leverage resolver."""
    return resolve_v4_sl_lev_scaled(l_cap, btc_atr_pct)


def resolve_cascade_sl_lev(l_cap: float, atr_pct: float) -> tuple[float, float]:
    atr = float(atr_pct) if atr_pct == atr_pct and atr_pct > 0 else 0.04
    sl_max = min(0.25, 0.80 / l_cap) if l_cap > 3.0 + 1e-9 else 0.25
    sl_pct = float(min(sl_max, max(0.08, 3.5 * atr)))
    lev = float(min(l_cap, 0.80 / sl_pct))
    return sl_pct, lev


def resolve_vrp_sl_lev(l_cap: float, atr_pct: float, btc_atr_pct: float) -> tuple[float, float, float, float]:
    """VRP_AltBeta isolated-margin stops and leverage for the alt short and BTC long."""
    atr = float(atr_pct) if atr_pct == atr_pct and atr_pct > 0 else 0.04
    btc_atr = float(btc_atr_pct) if btc_atr_pct == btc_atr_pct and btc_atr_pct > 0 else 0.03
    if l_cap <= 3.0 + 1e-9:
        sl_pct = float(min(0.25, max(0.12, 4.5 * atr)))
        sl2 = float(min(0.20, max(0.10, 4.5 * btc_atr)))
    else:
        sl_max_safe = 0.80 / float(l_cap)
        sl_pct = float(min(min(0.25, sl_max_safe), max(0.08, 4.5 * atr)))
        sl2 = float(min(min(0.20, sl_max_safe), max(0.08, 4.5 * btc_atr)))
    lev = min(float(l_cap), 0.80 / sl_pct)
    lev2 = min(float(l_cap), 0.80 / sl2)
    return sl_pct, sl2, lev, lev2


def resolve_basis_sl_lev(target_lev: float, atr_pct: float) -> tuple[float, float]:
    atr = float(atr_pct) if atr_pct == atr_pct and atr_pct > 0 else 0.04
    sl_floor = 0.10 if target_lev <= 3.0 + 1e-9 else 0.08
    cat_sl_pct = min(max(3.5 * atr, sl_floor), 0.45 / target_lev)
    lev_eff = max(0.25, min(target_lev, 0.45 / max(cat_sl_pct, 0.05)))
    return cat_sl_pct, lev_eff


def liquidation_price(entry_px: float, direction: int, eff_margin: float, margin: float, notional: float) -> float:
    return float(entry_px) * (
        1.0 - float(direction) * (float(eff_margin) - LIQ_EQUITY_FRAC * float(margin)) / float(notional)
    )


def stop_protects_from_liq(direction: int, stop_px: float, liq_px: float) -> bool:
    if direction == 1:
        return stop_px > liq_px
    return stop_px < liq_px


def check_stop_and_liq(
    *,
    direction: int,
    entry_px: float,
    stop_px: float,
    margin: float,
    notional: float,
    entry_fee: float,
    funding_pnl: float,
    open_px: float,
    high_px: float,
    low_px: float,
    half_fee: float,
    impact_exit: float = 0.0,
) -> tuple[bool, str, float]:
    """Return (closed, reason, net_pnl) using isolated-margin 4H High/Low checks."""
    d = int(direction)
    eff_m = float(margin) - float(entry_fee) + float(funding_pnl)
    worst_px = low_px if d == 1 else high_px
    worst_unreal = float(notional) * d * (worst_px / entry_px - 1.0)

    if (eff_m + worst_unreal) <= LIQ_EQUITY_FRAC * margin:
        open_unreal = float(notional) * d * (open_px / entry_px - 1.0)
        liq_px = liquidation_price(entry_px, d, eff_m, margin, notional)
        if (eff_m + open_unreal <= LIQ_EQUITY_FRAC * margin) or (not stop_protects_from_liq(d, stop_px, liq_px)):
            return True, "LIQ", -float(margin)

    sl_hit = (low_px <= stop_px) if d == 1 else (high_px >= stop_px)
    if sl_hit:
        fill = min(open_px, stop_px) if d == 1 else max(open_px, stop_px)
        unreal = float(notional) * d * (fill / entry_px - 1.0)
        rem_eq = eff_m + unreal - float(notional) * (half_fee + impact_exit)
        if rem_eq <= LIQ_EQUITY_FRAC * margin:
            return True, "LIQ", -float(margin)
        return True, "SL", max(-float(margin), rem_eq - float(margin))
    return False, "", 0.0


def time_exit_pnl(
    *,
    direction: int,
    entry_px: float,
    close_px: float,
    margin: float,
    notional: float,
    entry_fee: float,
    funding_pnl: float,
    half_fee: float,
    impact_exit: float = 0.0,
) -> float:
    eff_m = float(margin) - float(entry_fee) + float(funding_pnl)
    unreal = float(notional) * int(direction) * (close_px / entry_px - 1.0)
    exit_fee = float(notional) * (half_fee + impact_exit)
    return max(-float(margin), eff_m + unreal - exit_fee - float(margin))
