"""Square-root market-impact model used when capacity caps are enabled."""

from __future__ import annotations

import math

from superfusion.constants import EUR_USD


def calc_impact_leg(
    notional_eur: float,
    bar_quote_volume_usd: float,
    sigma_4h: float,
    atr_pct: float,
    eur_usd: float = EUR_USD,
) -> float:
    notional_usd = abs(float(notional_eur)) * float(eur_usd)
    qv = float(bar_quote_volume_usd) if bar_quote_volume_usd and bar_quote_volume_usd > 0 else 0.0
    if notional_usd <= 0.0 or qv <= 0.0:
        return 0.0
    participation = notional_usd / qv
    sig = float(sigma_4h) if sigma_4h == sigma_4h and sigma_4h > 0 else 0.02
    atr = float(atr_pct) if atr_pct == atr_pct and atr_pct > 0 else 0.04
    impact = 0.15 * sig * math.sqrt(participation) + 0.25 * atr * participation
    return float(min(0.05, max(0.0, impact)))


def capacity_cap_eur(
    adv_usd: float,
    bar_qvol_usd: float,
    adv_cap_frac: float,
    bar_cap_frac: float,
    eur_usd: float = EUR_USD,
) -> float:
    cap_adv = float(adv_cap_frac) * float(adv_usd) if adv_usd == adv_usd else 0.0
    cap_bar = float(bar_cap_frac) * float(bar_qvol_usd) if bar_qvol_usd == bar_qvol_usd else cap_adv
    return min(cap_adv, cap_bar) / float(eur_usd)
