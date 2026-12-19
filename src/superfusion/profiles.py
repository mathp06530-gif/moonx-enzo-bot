"""Verified STRICT PASS Super-Fusion portfolio profiles."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SleeveSpec:
    key: str
    engine: str
    weight: float
    lev_mult: float | None = None
    l_cap: float | None = None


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
    "SF5_45V4_25Casc_15BC_15VRP_L150": Profile(
        name="SF5_45V4_25Casc_15BC_15VRP_L150",
        sleeves=(
            SleeveSpec("V4", "V4_PAAllW", 0.45),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.25),
            SleeveSpec("BC", "BasisCarry_7D", 0.15),
            SleeveSpec("VRP", "VRP_AltBeta_Short_3x", 0.15),
        ),
        lev_mult=1.50,
        vault_frac=0.0,
        summary_en=(
            "5-engine 1.50x: 45% V4 + 25% Cascade + 15% BasisCarry + 15% VRP_AltBeta_Short_3x."
        ),
        summary_fr=(
            "Profil 5 moteurs 1,50x : 45% V4 + 25% Cascade + 15% BasisCarry + 15% VRP."
        ),
    ),
    "SF5_Asym_V4_5x_Casc_45x_VRP_45x": Profile(
        name="SF5_Asym_V4_5x_Casc_45x_VRP_45x",
        sleeves=(
            SleeveSpec("V4", "V4_PAAllW", 0.45, lev_mult=1.0, l_cap=5.0),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.30, lev_mult=1.5, l_cap=4.5),
            SleeveSpec("VRP", "VRP_AltBeta_Short_3x", 0.25, lev_mult=1.5, l_cap=4.5),
        ),
        lev_mult=1.0,
        vault_frac=0.0,
        summary_en=(
            "Asymmetric 5-engine mix: 45% V4 at 5.0x, 30% Cascade at 4.5x, "
            "25% VRP_AltBeta at 4.5x, zero BasisCarry."
        ),
        summary_fr=(
            "Mix asymétrique : 45% V4 à 5,0x, 30% Cascade à 4,5x, 25% VRP à 4,5x."
        ),
    ),
    "SF5_45H75_25Casc_15BC_15VRP": Profile(
        name="SF5_45H75_25Casc_15BC_15VRP",
        sleeves=(
            SleeveSpec("H75", "V4_HedgeBTC75", 0.45),
            SleeveSpec("Casc", "Cascade_PAAllW", 0.25),
            SleeveSpec("BC", "BasisCarry_7D", 0.15),
            SleeveSpec("VRP", "VRP_AltBeta_Short_3x", 0.15),
        ),
        lev_mult=1.0,
        vault_frac=0.0,
        summary_en=(
            "Ultra-stable 1.0x 5-engine mix: 45% HedgeBTC75 + 25% Cascade + "
            "15% BasisCarry + 15% VRP_AltBeta."
        ),
        summary_fr=(
            "Mix 5 moteurs ultra-stable 1,0x : 45% HedgeBTC75 + 25% Cascade + "
            "15% BasisCarry + 15% VRP."
        ),
    ),
}


ENGINE_BASE_L_CAP = {
    "V4_PAAllW": 5.0,
    "V4_HedgeBTC50": 5.0,
    "V4_HedgeBTC75": 5.0,
    "Cascade_PAAllW": 3.0,
    "BasisCarry_7D": 3.0,
    "VRP_AltBeta_Short_3x": 3.0,
    "AllWeather": 1.0,
}


def resolve_sleeve_l_cap(spec: SleeveSpec, profile_lev_mult: float) -> float:
    if spec.l_cap is not None:
        return float(spec.l_cap)
    lev = float(spec.lev_mult) if spec.lev_mult is not None else float(profile_lev_mult)
    return float(ENGINE_BASE_L_CAP[spec.engine]) * lev


def get_profile(name: str) -> Profile:
    try:
        return PROFILES[name]
    except KeyError as exc:
        known = ", ".join(PROFILES)
        raise ValueError(f"Unknown profile {name!r}. Choose one of: {known}") from exc
