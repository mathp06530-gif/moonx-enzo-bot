"""Envoi des ordres, avec stop obligatoire et fermeture si le stop n'est pas confirmé."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from bot.mcp_client import DryRunBlocked, MoonXError, ToolError
from bot.parsing import (
    LivePosition,
    parse_min_notional_text,
    parse_positions,
    parse_stop_orders,
    round_price,
)
from bot.safety_check import assess_stop
from bot.strategy import stop_is_valid, stop_price

Sleeper = Callable[[float], None]


@dataclass
class OpenResult:
    status: Literal["opened", "simulated", "skipped", "closed_unprotected", "error"]
    message: str
    position: dict | None = None
    journal: list[str] = field(default_factory=list)
    learned_min: float | None = None


def _pause(sleeper: Sleeper, attempt: int, attempts: int) -> None:
    if attempt < attempts - 1:
        sleeper(0.5 * (2**attempt))


def _read_positions(client: Any) -> tuple[list[LivePosition] | None, str | None]:
    try:
        payload = client.call_tool("list_futures_positions", {"mode": "futures"})
    except (MoonXError, ToolError) as exc:
        return None, str(exc)
    parsed = parse_positions(payload)
    if not parsed.ok:
        return None, parsed.error or "positions illisibles"
    return parsed.positions, None


def _read_stop_orders(client: Any) -> tuple[dict[str, list[float]] | None, str | None]:
    try:
        payload = client.call_tool("list_futures_tp_sl_orders", {"status": "active"})
    except (MoonXError, ToolError) as exc:
        return None, str(exc)
    parsed = parse_stop_orders(payload)
    if not parsed.ok:
        return None, parsed.error or "ordres TP/SL illisibles"
    by_id: dict[str, list[float]] = {}
    for order in parsed.orders:
        if order.stop_loss is not None:
            by_id.setdefault(order.position_id, []).append(order.stop_loss)
    return by_id, None


def _find_new_position(
    client: Any,
    coin: str,
    side: str,
    known_ids: set[str],
    sleeper: Sleeper,
    attempts: int,
) -> tuple[LivePosition | None, str | None]:
    """Cherche la position créée par l'ordre. Plusieurs candidats = ambigu, on ne choisit pas."""
    last_error = "position introuvable après l'ordre"
    for attempt in range(attempts):
        positions, error = _read_positions(client)
        if error or positions is None:
            last_error = error or last_error
            _pause(sleeper, attempt, attempts)
            continue
        fresh = [
            position
            for position in positions
            if position.position_id not in known_ids and position.coin == coin and position.side == side
        ]
        if len(fresh) == 1:
            return fresh[0], None
        if len(fresh) > 1:
            return None, (
                f"{coin} : plusieurs positions nouvelles, impossible de savoir laquelle protéger. "
                "Aucune n'est fermée automatiquement."
            )
        last_error = f"{coin} : aucune position nouvelle trouvée après l'ordre"
        _pause(sleeper, attempt, attempts)
    return None, last_error


def _stop_confirmed(
    client: Any,
    position_id: str,
    expected_sl: float,
    sleeper: Sleeper,
    attempts: int,
) -> bool:
    for attempt in range(attempts):
        positions, _pos_error = _read_positions(client)
        orders, orders_error = _read_stop_orders(client)
        position_sl = None
        if positions is not None:
            for position in positions:
                if position.position_id == position_id:
                    position_sl = position.stop_loss
                    break
        order_sls = [] if orders is None else orders.get(position_id, [])
        orders_readable = orders is not None and orders_error is None
        assessment = assess_stop(expected_sl, position_sl, order_sls, orders_readable)
        if assessment.status == "ok":
            return True
        _pause(sleeper, attempt, attempts)
    return False


def _close_unprotected(client: Any, position_id: str, coin: str, reason: str) -> OpenResult:
    logging.error("%s : %s. Fermeture de la position %s.", coin, reason, position_id)
    try:
        client.call_tool("close_futures_position", {"positionId": position_id, "percentage": 100})
    except (MoonXError, ToolError, DryRunBlocked) as exc:
        logging.error("%s : fermeture de protection impossible : %s", coin, exc)
        return OpenResult(
            "error",
            f"{coin} : stop non confirmé et fermeture impossible ({exc})",
            position={
                "coin": coin,
                "positionId": position_id,
                "sl_confirmed": False,
                "protection_note": reason,
            },
            journal=[f"{coin} : STOP NON CONFIRMÉ, fermeture impossible, à traiter d'urgence"],
        )
    positions, error = _read_positions(client)
    still_there = error is not None or positions is None or any(
        position.position_id == position_id for position in positions
    )
    if still_there:
        return OpenResult(
            "error",
            f"{coin} : stop non confirmé, la fermeture n'a pas été vérifiée",
            position={
                "coin": coin,
                "positionId": position_id,
                "sl_confirmed": False,
                "protection_note": reason,
            },
            journal=[f"{coin} : STOP NON CONFIRMÉ, position peut-être encore ouverte"],
        )
    return OpenResult(
        "closed_unprotected",
        f"{coin} : position fermée car le stop n'a pas pu être confirmé ({reason})",
        journal=[f"{coin} : position fermée immédiatement, stop non confirmé"],
    )


def open_protected(
    client: Any,
    *,
    symbol: str,
    coin: str,
    side: str,
    margin: float,
    leverage: int,
    distance: float,
    reference_price: float,
    known_ids: set[str],
    notional: float,
    dry_run: bool,
    sleeper: Sleeper,
    read_attempts: int = 3,
) -> OpenResult:
    """Ouvre au marché avec stop, puis vérifie. Sans confirmation, ferme."""
    try:
        provisional = round_price(stop_price(side, reference_price, distance))
    except ValueError as exc:
        return OpenResult("skipped", f"{coin} : stop non calculé ({exc})")
    if not stop_is_valid(side, reference_price, provisional):
        return OpenResult(
            "skipped",
            f"{coin} : stopLossPrice {provisional} invalide par rapport au prix {reference_price}. Ordre non envoyé.",
        )

    order = {
        "symbol": symbol,
        "side": side,
        "marginUsdt": margin,
        "leverage": int(leverage),
        "mode": "futures",
        "marginMode": "isolated",
        "stopLossPrice": provisional,
    }
    logging.info(
        "%s : ordre préparé %s levier %sx marge %s SL provisoire %s (prix de référence %s)",
        coin,
        side,
        leverage,
        margin,
        provisional,
        reference_price,
    )
    if dry_run:
        return OpenResult(
            "simulated",
            f"{coin} : SIMULATION, ordre non envoyé",
            journal=[f"{coin} : SIMULATION, aucun ordre envoyé (SL prévu {provisional})"],
        )

    try:
        client.call_tool("open_futures_position", order)
    except DryRunBlocked as exc:
        return OpenResult("skipped", str(exc))
    except (MoonXError, ToolError) as exc:
        created, find_error = _find_new_position(client, coin, side, known_ids, sleeper, 2)
        if created is None:
            learned = parse_min_notional_text(str(exc))
            return OpenResult("error", f"{coin} : {exc}", learned_min=learned, journal=[f"{coin} : {exc}"])
        if find_error:
            return OpenResult("error", find_error, journal=[find_error])
        logging.error("%s : l'ouverture a renvoyé une erreur mais une position existe. Contrôle du stop.", coin)
        return _protect_existing(
            client,
            created,
            coin=coin,
            side=side,
            distance=distance,
            leverage=leverage,
            margin=margin,
            notional=notional,
            sleeper=sleeper,
            read_attempts=read_attempts,
        )

    created, find_error = _find_new_position(
        client, coin, side, known_ids, sleeper, read_attempts
    )
    if created is None:
        message = find_error or f"{coin} : position introuvable après l'ordre"
        logging.error(message)
        return OpenResult("error", message, journal=[message])
    return _protect_existing(
        client,
        created,
        coin=coin,
        side=side,
        distance=distance,
        leverage=leverage,
        margin=margin,
        notional=notional,
        sleeper=sleeper,
        read_attempts=read_attempts,
    )


def _protect_existing(
    client: Any,
    created: LivePosition,
    *,
    coin: str,
    side: str,
    distance: float,
    leverage: int,
    margin: float,
    notional: float,
    sleeper: Sleeper,
    read_attempts: int,
) -> OpenResult:
    if created.entry is None or created.entry <= 0:
        return _close_unprotected(client, created.position_id, coin, "prix d'entrée illisible")
    try:
        expected = round_price(stop_price(side, created.entry, distance))
    except ValueError as exc:
        return _close_unprotected(client, created.position_id, coin, str(exc))
    if not stop_is_valid(side, created.entry, expected):
        return _close_unprotected(
            client, created.position_id, coin, "stop calculé du mauvais côté de l'entrée"
        )

    if not _stop_confirmed(client, created.position_id, expected, sleeper, read_attempts):
        try:
            client.call_tool(
                "set_futures_tp_sl",
                {
                    "positionId": created.position_id,
                    "stopLossPrice": expected,
                    "stopLossCloseFraction": 100,
                },
            )
        except (MoonXError, ToolError) as exc:
            return _close_unprotected(client, created.position_id, coin, f"pose du stop impossible : {exc}")
        if not _stop_confirmed(client, created.position_id, expected, sleeper, read_attempts):
            return _close_unprotected(client, created.position_id, coin, "stop toujours absent après pose")

    record = {
        "coin": coin,
        "positionId": created.position_id,
        "side": side,
        "entry": created.entry,
        "D": distance,
        "sl": expected,
        "leverage": int(leverage),
        "margin": margin,
        "notional": notional,
        "opened_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sl_confirmed": True,
        "initial_sl": expected,
        "best_close": created.entry,
        "sl_updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return OpenResult("opened", f"{coin} : position ouverte, stop confirmé", position=record)


def protect_filled(
    client: Any,
    created: LivePosition,
    *,
    coin: str,
    side: str,
    distance: float,
    leverage: int,
    margin: float,
    notional: float,
    sleeper: Sleeper,
    read_attempts: int,
) -> OpenResult:
    """Protège une position déjà ouverte (reprise après plantage)."""
    return _protect_existing(
        client,
        created,
        coin=coin,
        side=side,
        distance=distance,
        leverage=leverage,
        margin=margin,
        notional=notional,
        sleeper=sleeper,
        read_attempts=read_attempts,
    )


def rescue_unconfirmed(
    client: Any,
    tracked: dict,
    *,
    dry_run: bool,
    sleeper: Sleeper,
    read_attempts: int,
) -> Literal["ok", "simulated", "closed", "still_open"]:
    """Termine une ouverture dont le stop n'avait pas été confirmé : on confirme, ou on ferme."""
    coin = str(tracked.get("coin") or "?")
    position_id = tracked.get("positionId")
    if not isinstance(position_id, str) or not position_id:
        logging.error("%s : protection inachevée sans positionId", coin)
        return "still_open"
    if dry_run:
        logging.error("%s : SIMULATION, position au stop non confirmé laissée en l'état", coin)
        return "simulated"
    expected = tracked.get("sl")
    side = tracked.get("side")
    entry = tracked.get("entry")
    can_try = (
        isinstance(expected, (int, float))
        and isinstance(entry, (int, float))
        and side in {"long", "short"}
        and stop_is_valid(side, float(entry), float(expected))
    )
    if can_try and _stop_confirmed(client, position_id, float(expected), sleeper, read_attempts):
        tracked["sl_confirmed"] = True
        logging.info("%s : stop finalement confirmé", coin)
        return "ok"
    if can_try:
        try:
            client.call_tool(
                "set_futures_tp_sl",
                {
                    "positionId": position_id,
                    "stopLossPrice": float(expected),
                    "stopLossCloseFraction": 100,
                },
            )
        except (MoonXError, ToolError) as exc:
            logging.error("%s : repose du stop impossible (%s), fermeture", coin, exc)
        else:
            if _stop_confirmed(client, position_id, float(expected), sleeper, read_attempts):
                tracked["sl_confirmed"] = True
                logging.info("%s : stop reposé et confirmé", coin)
                return "ok"
    closed = _close_unprotected(client, position_id, coin, "protection inachevée au passage précédent")
    if closed.status == "closed_unprotected":
        return "closed"
    return "still_open"


def close_full(client: Any, position_id: str, dry_run: bool) -> str | None:
    """Ferme à 100 %. Retourne un message d'erreur, ou None si l'ordre est parti (ou simulé)."""
    if dry_run:
        return None
    try:
        client.call_tool("close_futures_position", {"positionId": position_id, "percentage": 100})
    except (MoonXError, ToolError) as exc:
        return str(exc)
    return None
