"""Journal français, affiché aussi dans les logs GitHub Actions."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path


def fmt_num(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def now_heading(moment: datetime | None = None) -> str:
    current = moment or datetime.now(timezone.utc)
    return current.strftime("%Y-%m-%d %H:%M UTC")


def coin_line(
    coin: str,
    close: float,
    ema50: float,
    ema200: float,
    trend_label: str,
    atr: float,
    distance: float,
    position_label: str,
    blocked: bool,
    action: str,
) -> str:
    return (
        f"[{coin}] | Clôture 4h {fmt_num(close)} | EMA50 {fmt_num(ema50)} | EMA200 {fmt_num(ema200)} "
        f"| Tendance {trend_label} | ATR20 {fmt_num(atr)} | D {fmt_num(distance * 100)} % "
        f"| Position {position_label} | Blocage {'O' if blocked else 'N'} | Action {action}"
    )


def order_line(
    coin: str,
    side_label: str,
    entry: float,
    stop: float,
    leverage: int,
    margin: float,
    notional: float,
    risk: float,
) -> str:
    return (
        f"{coin}, Sens {side_label}, Prix d'entrée {fmt_num(entry)}, SL {fmt_num(stop)}, "
        f"Levier {leverage}x, Marge {fmt_num(margin)} USDT, Notionnel {fmt_num(notional)} USDT, "
        f"Risque {fmt_num(risk)} USDT"
    )


def sizing_line(coin: str, target: float | None, minimum: float | None, decision: str) -> str:
    target_text = fmt_num(target) if target is not None else "inconnu"
    min_text = fmt_num(minimum) if minimum is not None else "inconnu"
    return f"{coin}, Notionnel cible {target_text}, Minimum lu {min_text}, Décision {decision}"


def fmt_price(value: float) -> str:
    if value >= 1000:
        digits = 2
    elif value >= 1:
        digits = 4
    elif value >= 0.01:
        digits = 6
    else:
        digits = 8
    return fmt_num(value, digits)


def trail_line(coin: str, old: float, new: float, best: float, atr: float) -> str:
    return (
        f"{coin}, ancien SL {fmt_price(old)}, nouveau SL {fmt_price(new)}, "
        f"meilleure clôture {fmt_price(best)}, ATR {fmt_price(atr)}"
    )


def close_line(coin: str, reason: str, pnl: float | None) -> str:
    pnl_text = f"{fmt_num(pnl)} USDT" if pnl is not None else "inconnu"
    return f"{coin}, Raison {reason}, PnL {pnl_text}"


def append_section(path: Path, title: str, lines: list[str]) -> None:
    """Ajoute une section et recopie chaque ligne dans le journal Actions."""
    logging.info(title)
    for line in lines:
        logging.info(line)
    if not lines:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    block = "\n".join([f"## {title}", *[f"- {line}" for line in lines]])
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    spacer = "\n" if existing.strip() else ""
    path.write_text(existing + spacer + block + "\n", encoding="utf-8")
