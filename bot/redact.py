"""Masque le jeton MoonX dans tout texte journalisé."""

from __future__ import annotations

import os
import re

_TOKEN_QUERY = re.compile(r"(token=)[^&\s\"']+", re.IGNORECASE)
_MCP_URL = re.compile(r"https://api\.moon-x\.io/mcp\?token=[^&\s\"']+", re.IGNORECASE)


def redact(text: str) -> str:
    """Retire l'URL MCP et le jeton. Ne journalise jamais le secret."""
    if not text:
        return text
    cleaned = _MCP_URL.sub("https://api.moon-x.io/mcp?token=***", text)
    cleaned = _TOKEN_QUERY.sub(r"\1***", cleaned)
    secret = os.environ.get("MOONX_MCP_URL", "")
    if secret and secret in cleaned:
        cleaned = cleaned.replace(secret, "https://api.moon-x.io/mcp?token=***")
    return cleaned
