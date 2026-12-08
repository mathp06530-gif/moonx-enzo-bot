"""Configuration lue dans l'environnement. Aucun secret n'est journalisé."""

from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Risque par trade. Plafond dur : 3 %.
MODE_RISK = {
    "BOOSTER": 0.03,
    "AGRESSIF": 0.02,
    "EQUILIBRE": 0.01,
}
MAX_RISK = 0.03
COINS = ("BTC", "ETH", "BNB", "SOL", "XRP", "ADA", "DOGE", "AVAX", "LINK", "INJ")


class ConfigError(Exception):
    """Réglage illisible : le bot ne doit pas trader."""


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def parse_dry_run(value: str | None) -> bool:
    """True = simulation. Absent ou vide = False, donc trading réel."""
    if value is None:
        return False
    raw = value.strip().lower()
    if raw == "":
        return False
    if raw in {"1", "true", "yes", "oui", "on"}:
        return True
    if raw in {"0", "false", "no", "non", "off"}:
        return False
    raise ConfigError(
        f"DRY_RUN={value!r} est illisible. Valeurs acceptées : true ou false. Aucun ordre envoyé."
    )


def parse_mode(value: str | None) -> tuple[str, float]:
    """Retourne (nom, fraction de risque). Absent = BOOSTER à 3 %."""
    if value is None or value.strip() == "":
        return "BOOSTER", MODE_RISK["BOOSTER"]
    key = _strip_accents(value.strip()).upper()
    if key not in MODE_RISK:
        raise ConfigError(
            f"MODE={value!r} est inconnu. Valeurs acceptées : BOOSTER, AGRESSIF, EQUILIBRE. "
            "Aucun ordre envoyé."
        )
    risk = min(MODE_RISK[key], MAX_RISK)
    return key, risk


def parse_min_notional(value: str | None) -> float | None:
    """Minimum de notionnel fixé explicitement par le propriétaire. Absent = inconnu."""
    if value is None or value.strip() == "":
        return None
    try:
        number = float(value.strip().replace(",", "."))
    except ValueError as exc:
        raise ConfigError(
            f"MIN_NOTIONAL_USDT={value!r} n'est pas un nombre. Aucun ordre envoyé."
        ) from exc
    if number <= 0 or number > 1_000_000:
        raise ConfigError(
            f"MIN_NOTIONAL_USDT={value!r} est hors limites. Aucun ordre envoyé."
        )
    return number


def parse_force_strategy(value: str | None) -> bool:
    if value is None or value.strip() == "":
        return False
    return value.strip().lower() in {"1", "true", "yes", "oui", "on"}


def load_dotenv(path: Path | None = None) -> None:
    """Charge un .env local sans écraser les variables déjà définies, sans les afficher."""
    env_path = path or (ROOT / ".env")
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, raw_value = stripped.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        os.environ[key] = raw_value.strip().strip('"').strip("'")


@dataclass(frozen=True)
class Config:
    dry_run: bool
    mode: str
    risk: float
    force_strategy: bool
    min_notional: float | None
    state_path: Path
    journal_path: Path
    shapes_path: Path

    @classmethod
    def from_env(cls) -> "Config":
        mode, risk = parse_mode(os.environ.get("MODE"))
        return cls(
            dry_run=parse_dry_run(os.environ.get("DRY_RUN")),
            mode=mode,
            risk=risk,
            force_strategy=parse_force_strategy(os.environ.get("FORCE_STRATEGY")),
            min_notional=parse_min_notional(os.environ.get("MIN_NOTIONAL_USDT")),
            state_path=ROOT / "state" / "state.json",
            journal_path=ROOT / "logs" / "journal.md",
            shapes_path=ROOT / "logs" / "formes-premier-run.json",
        )
