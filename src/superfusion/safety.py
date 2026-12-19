"""Hard paper-trading lock. Live exchange order placement is forbidden."""

from __future__ import annotations

import ast
from pathlib import Path

from superfusion.constants import PAPER_ONLY, PAPER_TRADING_LABEL

FORBIDDEN_LIVE_MARKERS = (
    "open_futures_position",
    "open_forex_position",
    "open_futures_limit_order",
    "close_futures_position",
    "create_order",
    "fapi/v1/order",
    "sapi/v1/capital",
    "place_order",
    "LIVE_TRADING",
)


class PaperOnlyViolation(RuntimeError):
    """Raised when any live-trading path is requested."""


def assert_paper_only() -> None:
    if PAPER_ONLY is not True:
        raise PaperOnlyViolation(
            f"{PAPER_TRADING_LABEL}: PAPER_ONLY lock is not True. Refusing to run."
        )


def refuse_live_execution(action: str = "live order") -> None:
    assert_paper_only()
    raise PaperOnlyViolation(
        f"{PAPER_TRADING_LABEL}: {action} is permanently disabled. "
        "This bot simulates fills only."
    )


def scan_source_for_live_markers(root: Path) -> list[str]:
    """Return source hits that look like live order placement."""
    hits: list[str] = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for marker in FORBIDDEN_LIVE_MARKERS:
            if marker in text and path.name != "safety.py":
                hits.append(f"{path}:{marker}")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                name = node.func.attr.lower()
                if name in {"create_order", "place_order", "new_order"}:
                    hits.append(f"{path}:{name}")
    return hits
