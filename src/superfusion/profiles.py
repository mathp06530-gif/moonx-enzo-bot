"""Verified STRICT PASS Super-Fusion portfolio profiles."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SleeveSpec:
    key: str
    engine: str
    weight: float


@dataclass(frozen=True)
class Profile:
    name: str
    sleeves: tuple[SleeveSpec, ...]
    lev_mult: float
    vault_frac: float
    summary_en: str
    summary_fr: str


PROFILES: dict[str, Profile] = {
    "SF_60V4_40Casc": Profile(
        name="SF_60V4_40Casc",
        sleeves=(
            SleeveSpec("V4", "V4_PAAllW", 0.60),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.40),
        ),
        lev_mult=1.0,
        vault_frac=0.0,
        summary_en=(
            "Default #1 on 4.5Y: 60% V4_PAAllW + 40% Cascade_Drop6_PAAllW_3x. "
            "Verified 13.20M EUR on 125k, +14.36%/mo OOS, 26/30 green months, "
            "OOS DD -46.6%, 4.5Y DD -53.8%. Two sleeves, suitable for 246 EUR."
        ),
        summary_fr=(
            "Profil par défaut n°1 sur 4,5 ans : 60% V4_PAAllW + 40% Cascade. "
            "13,20 M EUR sur 125k, +14,36%/mois OOS, 26/30 mois verts."
        ),
    ),
    "SF_50Hedge75_25Casc_25BC": Profile(
        name="SF_50Hedge75_25Casc_25BC",
        sleeves=(
            SleeveSpec("H75", "V4_HedgeBTC75", 0.50),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.25),
            SleeveSpec("BC", "BasisCarry_7D", 0.25),
        ),
        lev_mult=1.0,
        vault_frac=0.0,
        summary_en=(
            "Best full-cycle risk/reward: +11.93%/mo OOS, OOS DD -33.5%, "
            "4.5Y DD -38.4%, 26/30 green months."
        ),
        summary_fr=(
            "Meilleur couple rendement/risque cycle complet : +11,93%/mois OOS, "
            "DD OOS -33,5%, DD 4,5 ans -38,4%."
        ),
    ),
    "SF_50V4_25Casc_25BC": Profile(
        name="SF_50V4_25Casc_25BC",
        sleeves=(
            SleeveSpec("V4", "V4_PAAllW", 0.50),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.25),
            SleeveSpec("BC", "BasisCarry_7D", 0.25),
        ),
        lev_mult=1.0,
        vault_frac=0.0,
        summary_en=(
            "Balanced 4-engine 1.0x: +13.84%/mo OOS, DD -41.6% OOS / -42.0% 4.5Y."
        ),
        summary_fr=(
            "Fusion 4 moteurs équilibrée 1,0x : +13,84%/mois OOS, "
            "DD -41,6% OOS / -42,0% sur 4,5 ans."
        ),
    ),
    "SF_50V4_25Casc_25BC_L150": Profile(
        name="SF_50V4_25Casc_25BC_L150",
        sleeves=(
            SleeveSpec("V4", "V4_PAAllW", 0.50),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.25),
            SleeveSpec("BC", "BasisCarry_7D", 0.25),
        ),
        lev_mult=1.50,
        vault_frac=0.0,
        summary_en=(
            "Aggressive verified 1.50x ceiling: +18.63%/mo OOS, 246 -> 38,626 EUR, "
            "OOS DD -58.2%, 4.5Y DD -81.0%."
        ),
        summary_fr=(
            "Plafond agressif vérifié 1,50x : +18,63%/mois OOS, 246 -> 38 626 EUR, "
            "DD OOS -58,2%, DD 4,5 ans -81,0%."
        ),
    ),
}


def get_profile(name: str) -> Profile:
    try:
        return PROFILES[name]
    except KeyError as exc:
        known = ", ".join(PROFILES)
        raise ValueError(f"Unknown profile {name!r}. Choose one of: {known}") from exc
