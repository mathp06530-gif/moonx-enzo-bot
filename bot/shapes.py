"""Décrit la forme d'une réponse (clés et types), sans valeurs ni secret."""

from __future__ import annotations

import json
from typing import Any


def describe_shape(value: Any, depth: int = 0) -> Any:
    """Squelette JSON : types et clés seulement. Les chaînes ne sont pas copiées."""
    if depth > 8:
        return "profondeur_max"
    if isinstance(value, dict):
        return {str(key): describe_shape(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        if not value:
            return ["liste_vide"]
        return [describe_shape(value[0], depth + 1), f"longueur={len(value)}"]
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    if value is None:
        return "null"
    return type(value).__name__


def shape_json(value: Any) -> str:
    return json.dumps(describe_shape(value), ensure_ascii=False, indent=2, sort_keys=True)


class ShapeLog:
    """Accumule les formes du premier passage."""

    def __init__(self) -> None:
        self.entries: dict[str, Any] = {}

    def record(self, tool: str, payload: Any, error: str | None = None) -> None:
        shape = describe_shape(payload) if error is None else None
        key = tool
        if key in self.entries and error is None:
            previous = self.entries[key].get("forme")
            if previous == shape:
                return
            key = f"{tool}#{sum(1 for name in self.entries if str(name).startswith(tool))}"
        self.entries[key] = {
            "forme": shape,
            "erreur": error,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "note": (
                "Formes brutes du premier passage (clés et types uniquement). "
                "Aucune valeur de compte, aucun jeton."
            ),
            "outils": self.entries,
        }
