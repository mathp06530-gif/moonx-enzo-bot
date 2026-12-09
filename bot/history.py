"""Historique CSV pour le bilan. Aucun secret n'est écrit."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

from bot.redact import redact

EQUITY_COLUMNS = (
    "horodatage_utc",
    "capital_total",
    "solde_dispo_futures",
    "marge_engagee",
    "pnl_latent",
    "nb_positions",
)
TRADE_COLUMNS = (
    "position_id",
    "crypto",
    "sens",
    "ouverture_utc",
    "prix_entree",
    "levier",
    "marge",
    "notionnel",
    "sl_initial",
    "risque_usdt",
    "d_pct",
    "fermeture_utc",
    "prix_sortie",
    "raison",
    "pnl_realise",
    "frais",
    "duree_heures",
)
ORDER_COLUMNS = ("horodatage_utc", "crypto", "type", "prix", "resultat")

# Lecture du compte au run du 08/12/2026 21:21 UTC, avant d'inventer un disponible.
OPENING_EQUITY = {
    "horodatage_utc": "2026-12-08T21:21:00Z",
    "capital_total": 17.9482,
    "solde_dispo_futures": 17.9482,
    "pnl_latent": 0.0,
}


def _clean(value: object) -> str:
    if value is None:
        return ""
    text = redact(str(value))
    if any(mark in text.lower() for mark in ("token=", "mcp_", "api.moon-x.io")):
        return ""
    return text


def _num(value: float | None, digits: int = 8) -> str:
    if value is None:
        return ""
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _write_rows(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _clean(row.get(key, "")) for key in columns})


def _append(path: Path, columns: tuple[str, ...], row: dict[str, object]) -> None:
    rows = _read_rows(path)
    rows.append({key: _clean(row.get(key, "")) for key in columns})
    _write_rows(path, columns, rows)


def _hour(timestamp: str) -> str:
    return timestamp[:13]


class History:
    def __init__(self, logs_dir: Path) -> None:
        self.equity_path = logs_dir / "equity.csv"
        self.trades_path = logs_dir / "trades.csv"
        self.orders_path = logs_dir / "orders.csv"

    def record_equity(
        self,
        timestamp: str,
        capital_total: float | None,
        available: float | None,
        margin_used: float | None,
        unrealized: float | None,
        open_positions: int,
        *,
        four_hour: bool,
    ) -> bool:
        """Une ligne à chaque run 4h, et au plus une par heure sinon. Retourne True si écrit."""
        if not four_hour:
            existing = _read_rows(self.equity_path)
            if any(_hour(row.get("horodatage_utc", "")) == _hour(timestamp) for row in existing):
                return False
        _append(
            self.equity_path,
            EQUITY_COLUMNS,
            {
                "horodatage_utc": timestamp,
                "capital_total": _num(capital_total),
                "solde_dispo_futures": _num(available),
                "marge_engagee": _num(margin_used),
                "pnl_latent": _num(unrealized),
                "nb_positions": open_positions,
            },
        )
        return True

    def record_order(self, timestamp: str, coin: str, kind: str, price: float | None, result: str) -> None:
        if result not in {"OK", "erreur"}:
            result = "erreur"
        _append(
            self.orders_path,
            ORDER_COLUMNS,
            {
                "horodatage_utc": timestamp,
                "crypto": coin,
                "type": kind,
                "prix": _num(price),
                "resultat": result,
            },
        )

    def upsert_open_trade(self, row: dict[str, object]) -> None:
        rows = _read_rows(self.trades_path)
        pid = _clean(row.get("position_id", ""))
        if any(existing.get("position_id") == pid for existing in rows):
            return
        rows.append({key: _clean(row.get(key, "")) for key in TRADE_COLUMNS})
        _write_rows(self.trades_path, TRADE_COLUMNS, rows)

    def complete_trade(
        self,
        position_id: str,
        closed_at: str,
        exit_price: float | None,
        reason: str,
        realized_pnl: float | None,
        fees: float | None = None,
    ) -> None:
        rows = _read_rows(self.trades_path)
        for row in rows:
            if row.get("position_id") != position_id or row.get("fermeture_utc"):
                continue
            row["fermeture_utc"] = closed_at
            row["prix_sortie"] = _num(exit_price)
            row["raison"] = reason if reason in {"Stop", "Inversion", "autre"} else "autre"
            row["pnl_realise"] = _num(realized_pnl)
            row["frais"] = _num(fees)
            row["duree_heures"] = _duration_hours(row.get("ouverture_utc", ""), closed_at)
            _write_rows(self.trades_path, TRADE_COLUMNS, rows)
            return

    def record_partial_exit(
        self,
        position_id: str,
        coin: str,
        side: str,
        opened_at: str,
        exit_price: float | None,
        closed_at: str,
        realized_pnl: float | None,
        fees: float | None = None,
        notional: float | None = None,
    ) -> None:
        """Ligne séparée pour la moitié sortie, sans fermer le trade restant."""
        partial_id = f"{position_id}#partiel"
        rows = _read_rows(self.trades_path)
        if any(row.get("position_id") == partial_id for row in rows):
            return
        rows.append(
            {
                key: _clean(value)
                for key, value in {
                    "position_id": partial_id,
                    "crypto": coin,
                    "sens": side,
                    "ouverture_utc": opened_at,
                    "fermeture_utc": closed_at,
                    "prix_sortie": _num(exit_price),
                    "raison": "TP partiel",
                    "pnl_realise": _num(realized_pnl),
                    "frais": _num(fees),
                    "notionnel": _num(notional),
                    "duree_heures": _duration_hours(opened_at, closed_at),
                }.items()
            }
        )
        _write_rows(self.trades_path, TRADE_COLUMNS, rows)

    def backfill_open_shorts(self, positions: dict) -> None:
        """Complète trades, ordres et la première ligne d'equity si elles manquent."""
        if not _read_rows(self.equity_path):
            margins = [
                float(item["margin"])
                for item in positions.values()
                if isinstance(item, dict) and isinstance(item.get("margin"), (int, float))
            ]
            self.record_equity(
                OPENING_EQUITY["horodatage_utc"],
                OPENING_EQUITY["capital_total"],
                OPENING_EQUITY["solde_dispo_futures"],
                sum(margins) if margins else None,
                OPENING_EQUITY["pnl_latent"],
                len(positions),
                four_hour=True,
            )
        known_orders = {
            (row.get("horodatage_utc"), row.get("crypto"), row.get("type"))
            for row in _read_rows(self.orders_path)
        }
        for coin, tracked in positions.items():
            if not isinstance(tracked, dict):
                continue
            pid = str(tracked.get("positionId") or "")
            if not pid:
                continue
            entry = tracked.get("entry")
            sl = tracked.get("sl")
            notional = tracked.get("notional")
            distance = tracked.get("D")
            risk = None
            if isinstance(notional, (int, float)) and isinstance(distance, (int, float)):
                risk = float(notional) * float(distance)
            opened = str(tracked.get("opened_at") or "")
            self.upsert_open_trade(
                {
                    "position_id": pid,
                    "crypto": coin,
                    "sens": tracked.get("side") or "",
                    "ouverture_utc": opened,
                    "prix_entree": _num(float(entry)) if isinstance(entry, (int, float)) else "",
                    "levier": tracked.get("leverage") or "",
                    "marge": _num(float(tracked["margin"])) if isinstance(tracked.get("margin"), (int, float)) else "",
                    "notionnel": _num(float(notional)) if isinstance(notional, (int, float)) else "",
                    "sl_initial": _num(float(sl)) if isinstance(sl, (int, float)) else "",
                    "risque_usdt": _num(risk) if risk is not None else "",
                    "d_pct": _num(float(distance) * 100, 4) if isinstance(distance, (int, float)) else "",
                }
            )
            for kind, price in (("ouverture", entry), ("pose_sl", sl)):
                key = (opened, coin, kind)
                if key in known_orders or not isinstance(price, (int, float)):
                    continue
                self.record_order(opened, coin, kind, float(price), "OK")
                known_orders.add(key)


def _duration_hours(opened: str, closed: str) -> str:
    try:
        start = datetime.fromisoformat(opened.replace("Z", "+00:00"))
        end = datetime.fromisoformat(closed.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if end < start:
        return ""
    return _num((end - start).total_seconds() / 3600, 2)


def utc_now_stamp(moment: datetime | None = None) -> str:
    current = moment or datetime.now(timezone.utc)
    return current.strftime("%Y-%m-%dT%H:%M:%SZ")
