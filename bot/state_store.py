"""État du bot : positions qu'il a ouvertes, blocages, dernière bougie 4h."""

from __future__ import annotations

import json
from pathlib import Path

from bot.config import ConfigError


def default_state() -> dict:
    return {
        "version": 1,
        "mode": "BOOSTER",
        "shapes_logged": False,
        "last_processed_4h_candle_ts": None,
        "positions": {},
        "stop_blocks": {},
        "pending_close_reviews": {},
        "pending_open": None,
        "min_notionals": {},
        "retry_coins": [],
        "symbols": {},
        "alert_candle_ts": None,
        "alerted_error_keys": [],
    }


def load_state(path: Path) -> dict:
    if not path.exists():
        return default_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError("state/state.json n'est pas du JSON. Aucun ordre envoyé.") from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ConfigError("state/state.json a une version inconnue. Aucun ordre envoyé.")
    merged = default_state()
    merged.update(data)
    for key, empty in (
        ("positions", {}),
        ("stop_blocks", {}),
        ("pending_close_reviews", {}),
        ("min_notionals", {}),
        ("symbols", {}),
    ):
        if not isinstance(merged.get(key), dict):
            raise ConfigError(f"state.json : champ {key} illisible. Aucun ordre envoyé.")
    for key in ("retry_coins", "alerted_error_keys"):
        if not isinstance(merged.get(key), list):
            raise ConfigError(f"state.json : champ {key} illisible. Aucun ordre envoyé.")
    return merged


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
