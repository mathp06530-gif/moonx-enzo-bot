"""Un passage du bot : contrôle des stops, puis stratégie si une bougie 4h s'est close."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from bot.config import COINS, Config
from bot.execution import (
    close_full,
    open_protected,
    protect_filled,
    rescue_unconfirmed,
)
from bot.history import History
from bot.indicators import atr_wilder, ema_last
from bot.journal import (
    append_section,
    close_line,
    coin_line,
    fmt_num,
    now_heading,
    order_line,
    sizing_line,
    trail_line,
)
from bot.mcp_client import MoonXError, ToolError
from bot.partial_tp import (
    breakeven_stop,
    half_clears_minimum,
    partial_tp_price,
    price_passed_tp,
    size_roughly_halved,
)
from bot.parsing import (
    Candle,
    CapitalInfo,
    ClosedTrade,
    LivePosition,
    PositionsRead,
    StopOrdersRead,
    is_unknown_symbol_error,
    parse_candles,
    parse_capital,
    parse_min_notional_text,
    parse_positions,
    parse_price,
    parse_stop_orders,
    parse_trade_history,
    round_price,
    round_usdt,
)
from bot.safety_check import exit_was_stop, prices_match
from bot.shapes import ShapeLog, describe_shape
from bot.sizing import size_position
from bot.state_store import save_state
from bot.trailing import kept_stop, plan_trail, safety_action
from bot.strategy import (
    decide,
    is_candle_closed,
    FOUR_H_MS,
    latest_closed_open_ms,
    should_run_strategy,
    stop_is_valid,
    stop_price,
    trend_from_emas,
)

Sleeper = Callable[[float], None]
_SIDE_FR = {"long": "Long", "short": "Short"}
_TREND_FR = {"haussiere": "H", "baissiere": "B", "neutre": "N"}


@dataclass
class Analysis:
    close: float
    ema50: float
    ema200: float
    atr: float
    distance: float
    trend: str
    open_ms: int


@dataclass
class CycleResult:
    exit_code: int
    safety_lines: list[str] = field(default_factory=list)
    strategy_lines: list[str] = field(default_factory=list)


def run_cycle(
    client: Any,
    state: dict,
    cfg: Config,
    *,
    dry_run: bool,
    force: bool = False,
    now_ms: int | None = None,
    sleeper: Sleeper | None = None,
    read_attempts: int = 3,
) -> CycleResult:
    """Retourne 1 seulement pour une erreur nouvelle, afin que GitHub prévienne le propriétaire."""
    moment = now_ms if now_ms is not None else int(time.time() * 1000)
    pause = sleeper or time.sleep
    errors: list[str] = []
    safety_lines: list[str] = []
    strategy_lines: list[str] = []
    shapes = ShapeLog()
    log_shapes = not bool(state.get("shapes_logged"))
    state["mode"] = cfg.mode
    _safe_history(cfg, lambda history: history.backfill_open_shorts(state.get("positions") or {}))

    def fail(message: str) -> None:
        logging.error(message)
        errors.append(message)

    account_raw = _invoke(client, "get_account_overview", {}, shapes, log_shapes, fail)
    positions_raw = _invoke(
        client, "list_futures_positions", {"mode": "futures"}, shapes, log_shapes, fail
    )
    orders_raw = _invoke(
        client, "list_futures_tp_sl_orders", {"status": "active"}, shapes, log_shapes, fail
    )
    description_min = _read_published_minimum(client, shapes, log_shapes)

    if account_raw is None or positions_raw is None or orders_raw is None:
        fail("Lecture du compte interrompue. Aucun ordre envoyé.")
        return _finish(cfg, state, shapes, log_shapes, errors, safety_lines, strategy_lines, None, dry_run, moment)

    positions = parse_positions(positions_raw)
    if not positions.ok:
        fail(
            "POSITIONS ILLISIBLES : "
            + (positions.error or "forme inattendue")
            + ". Aucun ordre envoyé (une position manuelle pourrait être touchée par erreur)."
        )
        _log_shape("list_futures_positions", positions_raw)
        return _finish(cfg, state, shapes, log_shapes, errors, safety_lines, strategy_lines, None, dry_run, moment)

    orders = parse_stop_orders(orders_raw)
    if not orders.ok:
        fail(
            "ORDRES TP/SL ILLISIBLES : "
            + (orders.error or "forme inattendue")
            + ". Aucun stop modifié tant que la liste n'est pas claire."
        )
        _log_shape("list_futures_tp_sl_orders", orders_raw)

    capital_parsed = parse_capital(account_raw, positions.positions)
    capital: CapitalInfo | None = capital_parsed.value if capital_parsed.ok else None
    if capital is None:
        fail(
            "CAPITAL ILLISIBLE : "
            + (capital_parsed.error or "forme inattendue")
            + ". Aucune ouverture. Forme : "
            + json.dumps(describe_shape(account_raw), ensure_ascii=False)
        )
    else:
        logging.info(
            "Capital futures %s USDT retenu via %s. Marge libre lue : %s. "
            "Disponible unifié futures : %s.",
            fmt_num(capital.total),
            capital.formula,
            "inconnue" if capital.free_margin is None else fmt_num(capital.free_margin),
            "absent"
            if capital.unified_futures_available is None
            else fmt_num(capital.unified_futures_available),
        )
        if capital.components:
            parts = capital.components
            logging.info(
                "Composantes : total unifié %s, PnL latent %s, LOCKED_MARGIN %s, "
                "marge bloquée ajoutée %s, plafond availableFor.futures %s.",
                parts.get("unified_total"),
                parts.get("unrealized_pnl"),
                parts.get("locked_margin"),
                parts.get("locked_margin_added"),
                parts.get("available_for_futures"),
            )

    _resume_pending_open(client, state, positions, dry_run, pause, read_attempts, safety_lines, fail)
    _restore_reappeared(state, positions.positions)
    _reconcile_closed(
        client, state, positions.positions, shapes, log_shapes, safety_lines, fail, cfg.journal_path.parent
    )
    _rescue_open_protections(client, state, dry_run, pause, read_attempts, safety_lines, fail)

    if orders.ok:
        _safety_check(
            client, state, positions.positions, orders, dry_run, safety_lines, fail, cfg.journal_path.parent
        )
    else:
        logging.error("Contrôle des stops sauté : liste TP/SL illisible.")
    _watch_partial_fills(
        client, state, positions.positions, dry_run, safety_lines, fail, cfg.journal_path.parent
    )

    candle_book, latest = _load_candles(client, state, moment, shapes, log_shapes, fail)
    run_all = should_run_strategy(
        state.get("last_processed_4h_candle_ts"), latest, force=force
    )
    retry = [coin for coin in state.get("retry_coins", []) if coin in COINS]
    if run_all:
        targets = list(COINS)
    elif retry and latest is not None:
        targets = retry
        logging.info("Nouvel essai pour : %s", ", ".join(targets))
    else:
        targets = []
        if latest is None:
            fail("Aucune bougie 4h exploitable. Stratégie non exécutée.")
        else:
            logging.info(
                "Pas de nouvelle bougie 4h close depuis %s. Stratégie non exécutée.",
                _fmt_ms(state.get("last_processed_4h_candle_ts")),
            )

    if targets and latest is not None:
        if capital is None:
            logging.error("Stratégie sans ouverture : capital illisible. Les clôtures d'inversion restent possibles.")
        failed: list[str] = []
        for coin in targets:
            coin_failed = _trade_coin(
                client,
                state,
                cfg,
                coin=coin,
                candles=candle_book.get(coin),
                candle_error=candle_book.get(f"{coin}:erreur"),
                positions=positions.positions,
                capital=capital,
                positions_meta=positions,
                description_min=description_min,
                latest=latest,
                dry_run=dry_run,
                moment=moment,
                shapes=shapes,
                log_shapes=log_shapes,
                lines=strategy_lines,
                fail=fail,
                sleeper=pause,
                read_attempts=read_attempts,
            )
            if coin_failed:
                failed.append(coin)
        if run_all:
            state["retry_coins"] = failed
            state["last_processed_4h_candle_ts"] = latest
        else:
            untouched = [coin for coin in retry if coin not in targets]
            state["retry_coins"] = untouched + failed
        if strategy_lines:
            prefix = [
                ("SIMULATION : aucun ordre envoyé." if dry_run else "TRADING RÉEL."),
                f"Bougie 4h ouverte le {_fmt_ms(latest)}.",
            ]
            if capital is not None:
                prefix.append(
                    f"Capital {fmt_num(capital.total)} USDT ({capital.formula}). "
                    f"Mode {cfg.mode}, R = {fmt_num(cfg.risk * 100)} %."
                )
            strategy_lines[:0] = prefix

    _write_equity(cfg, capital, positions.positions, bool(run_all and latest is not None), moment)
    return _finish(
        cfg, state, shapes, log_shapes, errors, safety_lines, strategy_lines, latest, dry_run, moment
    )


def _invoke(client, name: str, arguments: dict, shapes: ShapeLog, enabled: bool, fail) -> Any | None:
    try:
        payload = client.call_tool(name, arguments)
    except (MoonXError, ToolError) as exc:
        if enabled:
            shapes.record(name, None, error=str(exc)[:400])
        fail(f"{name} a échoué : {exc}")
        return None
    if enabled:
        shapes.record(name, payload)
    return payload


def _read_published_minimum(client, shapes: ShapeLog, enabled: bool) -> float | None:
    try:
        payload = client.list_tools()
    except (MoonXError, ToolError, AttributeError) as exc:
        logging.info("Liste des outils illisible, minimum d'ordre non publié (%s).", exc)
        return None
    if enabled:
        shapes.record("tools/list", payload)
    texts: list[str] = []
    tools = payload.get("tools") if isinstance(payload, dict) else None
    if not isinstance(tools, list):
        return None
    for tool in tools:
        if isinstance(tool, dict) and isinstance(tool.get("description"), str):
            texts.append(tool["description"])
    found = parse_min_notional_text("\n".join(texts))
    if found is not None:
        logging.info("Minimum de notionnel lu dans la description des outils : %s USDT.", fmt_num(found))
    return found


def _resume_pending_open(client, state, positions: PositionsRead, dry_run, sleeper, attempts, lines, fail) -> None:
    pending = state.get("pending_open")
    if not isinstance(pending, dict):
        return
    coin = pending.get("coin")
    side = pending.get("side")
    known = set(pending.get("known_position_ids") or [])
    logging.error("Ouverture en attente retrouvée pour %s. Aucun second ordre : on cherche la position déjà créée.", coin)
    if dry_run:
        fail(f"{coin} : ouverture en attente, mais le passage est en simulation. Ordre non renvoyé.")
        return
    matches = [
        position
        for position in positions.positions
        if position.position_id not in known and position.coin == coin and position.side == side
    ]
    if len(matches) != 1:
        fail(
            f"{coin} : ouverture en attente, {len(matches)} position(s) correspondante(s). "
            "On n'en choisit pas une au hasard et on n'envoie pas un nouvel ordre."
        )
        return
    distance = pending.get("D")
    leverage = pending.get("leverage")
    margin = pending.get("margin")
    notional = pending.get("notional")
    if not all(isinstance(value, (int, float)) for value in (distance, leverage, margin, notional)):
        fail(f"{coin} : ouverture en attente illisible. Position non adoptée.")
        return
    result = protect_filled(
        client,
        matches[0],
        coin=str(coin),
        side=str(side),
        distance=float(distance),
        leverage=int(leverage),
        margin=float(margin),
        notional=float(notional),
        sleeper=sleeper,
        read_attempts=attempts,
    )
    state["pending_open"] = None
    _store_open_result(state, str(coin), result, lines, fail)


def _restore_reappeared(state: dict, positions: list[LivePosition]) -> None:
    live_ids = {position.position_id: position for position in positions}
    for coin, review in list(state.get("pending_close_reviews", {}).items()):
        tracked = review.get("tracked")
        pid = review.get("positionId")
        if isinstance(tracked, dict) and pid in live_ids and coin not in state["positions"]:
            state["positions"][coin] = tracked
            del state["pending_close_reviews"][coin]
            logging.info("%s : la position %s est réapparue, le suivi reprend.", coin, pid)


def _reconcile_closed(client, state, positions, shapes, log_shapes, lines, fail, logs_dir) -> None:
    live_ids = {position.position_id for position in positions}
    for coin, tracked in list(state.get("positions", {}).items()):
        pid = tracked.get("positionId")
        if not pid or pid in live_ids:
            continue
        if tracked.get("sl_confirmed") is False:
            continue
        outcome, trade = _find_trade(client, pid, shapes, log_shapes)
        state["positions"].pop(coin, None)
        if outcome != "found" or trade is None:
            state["pending_close_reviews"][coin] = {
                "positionId": pid,
                "tracked": tracked,
                "since": _utc_now(),
            }
            message = (
                f"{coin} : position {pid} absente, motif de sortie illisible. "
                "Pas de nouvelle position sur cette crypto tant que ce n'est pas clair."
            )
            fail(message)
            lines.append(message)
            continue
        was_stop = exit_was_stop(tracked.get("side", ""), trade.exit_price, tracked.get("sl"), trade.status)
        if was_stop is None:
            state["pending_close_reviews"][coin] = {
                "positionId": pid,
                "tracked": tracked,
                "since": _utc_now(),
            }
            message = f"{coin} : sortie trouvée mais on ne sait pas si c'est le stop. Nouvelle entrée bloquée."
            fail(message)
            lines.append(message)
            continue
        if was_stop:
            state["stop_blocks"][coin] = tracked.get("side")
            lines.append(close_line(coin, "Stop", trade.realized_pnl))
            _complete_csv(logs_dir, str(pid), "Stop", trade)
            logging.info("%s : sortie au stop, sens %s bloqué jusqu'au croisement inverse.", coin, tracked.get("side"))
        else:
            lines.append(close_line(coin, "Sortie hors stop", trade.realized_pnl))
            _complete_csv(logs_dir, str(pid), "autre", trade)
            logging.info("%s : position disparue hors stop, pas de blocage.", coin)


def _find_trade(client, position_id: str, shapes: ShapeLog, log_shapes: bool) -> tuple[str, ClosedTrade | None]:
    recorded = False
    for offset in (0, 200, 400):
        try:
            payload = client.call_tool(
                "get_futures_trade_history",
                {"limit": 200, "offset": offset, "mode": "futures"},
            )
        except (MoonXError, ToolError) as exc:
            logging.error("Historique futures illisible : %s", exc)
            return "unreadable", None
        if log_shapes and not recorded:
            shapes.record("get_futures_trade_history", payload)
            recorded = True
        parsed = parse_trade_history(payload)
        if not parsed.ok:
            logging.error("Historique futures refusé : %s", parsed.error)
            return "unreadable", None
        trades: list[ClosedTrade] = parsed.value
        for trade in trades:
            if trade.position_id == position_id:
                return "found", trade
        if not trades:
            break
    return "missing", None


def _rescue_open_protections(client, state, dry_run, sleeper, attempts, lines, fail) -> None:
    for coin, tracked in list(state.get("positions", {}).items()):
        if tracked.get("sl_confirmed") is not False:
            continue
        outcome = rescue_unconfirmed(
            client, tracked, dry_run=dry_run, sleeper=sleeper, read_attempts=attempts
        )
        if outcome == "closed":
            state["positions"].pop(coin, None)
            lines.append(f"{coin} : position fermée, le stop n'avait pas été confirmé")
        elif outcome == "ok":
            lines.append(f"{coin} : stop finalement confirmé")
        elif outcome == "simulated":
            lines.append(f"{coin} : SIMULATION, protection inachevée non modifiée")
        else:
            fail(f"{coin} : stop toujours non confirmé et fermeture non vérifiée")


def _safety_check(client, state, positions, orders: StopOrdersRead, dry_run, lines, fail, logs_dir) -> None:
    live = {position.position_id: position for position in positions}
    order_sls: dict[str, list[float]] = {}
    for order in orders.orders:
        if order.stop_loss is not None:
            order_sls.setdefault(order.position_id, []).append(order.stop_loss)
    manual_coins = _manual_coins(state, positions)
    for coin, tracked in list(state.get("positions", {}).items()):
        if coin in manual_coins:
            logging.info("%s : position manuelle aussi présente, contrôle de stop non touché.", coin)
            continue
        if tracked.get("sl_confirmed") is False:
            continue
        pid = tracked.get("positionId")
        live_position = live.get(pid)
        if live_position is None:
            continue
        recorded = tracked.get("sl")
        entry = tracked.get("entry")
        side = tracked.get("side")
        if not isinstance(recorded, (int, float)) or not isinstance(entry, (int, float)) or side not in {"long", "short"}:
            fail(f"{coin} : stop enregistré illisible, rien n'est envoyé")
            continue
        if float(recorded) <= 0:
            fail(f"{coin} : stop enregistré nul, rien n'est envoyé")
            continue
        observed = order_sls.get(pid, [])
        _init_trail_fields(tracked, observed)
        recorded = float(tracked.get("sl") or recorded)
        action = safety_action(side, recorded, observed)
        if action == "ok":
            continue
        if action == "adopt":
            tracked["sl"] = float(observed[0])
            logging.info(
                "%s : stop en place plus serré (%s), on le retient sans l'éloigner.",
                coin,
                fmt_num(float(observed[0])),
            )
            continue
        if action == "ambiguous":
            fail(f"{coin} : plusieurs stops actifs, aucun ordre envoyé pour ne pas créer de doublon")
            continue
        logging.error("%s : stop manquant ou plus éloigné. Repose du SL suivi à %s.", coin, fmt_num(recorded))
        if dry_run:
            lines.append(f"SIMULATION — {coin}, Prix du SL qui serait reposé {fmt_num(recorded)}")
            continue
        if not _send_stop(client, pid, recorded):
            _note_order(logs_dir, coin, "sl_repos", recorded, "erreur")
            fail(f"{coin} : impossible de reposer le stop. L'ancien prix reste celui de l'état.")
            continue
        confirmed = _active_stops(client, pid)
        if confirmed is None or not _exactly_one(confirmed, recorded):
            _note_order(logs_dir, coin, "sl_repos", recorded, "erreur")
            fail(f"{coin} : stop reposé non confirmé. L'état conserve {fmt_num(float(tracked['sl']))}.")
            continue
        tracked["sl"] = recorded
        _note_order(logs_dir, coin, "sl_repos", recorded, "OK")
        lines.append(f"{coin}, Prix du SL reposé {fmt_num(recorded)}")


def _load_candles(client, state, now_ms, shapes, log_shapes, fail) -> tuple[dict, int | None]:
    book: dict[str, Any] = {}
    latests: list[int] = []
    for coin in COINS:
        candles, error = _fetch_candles(client, state, coin, shapes, log_shapes)
        if error or candles is None:
            book[f"{coin}:erreur"] = error or "bougies illisibles"
            fail(f"{coin} : bougies illisibles ({error}). Aucun ordre sur cette crypto.")
            continue
        closed_open = latest_closed_open_ms([candle.open_ms for candle in candles], now_ms)
        if closed_open is None:
            book[f"{coin}:erreur"] = "aucune bougie 4h close"
            fail(f"{coin} : aucune bougie 4h close. Aucun ordre.")
            continue
        book[coin] = candles
        latests.append(closed_open)
    if not latests:
        return book, None
    latest = max(latests)
    return book, latest


def _fetch_candles(client, state, coin: str, shapes: ShapeLog, log_shapes: bool):
    saved = state.get("symbols", {}).get(coin)
    candidates = [saved] if isinstance(saved, str) and saved else [coin, f"{coin}USDT"]
    last_error = "bougies indisponibles"
    for index, symbol in enumerate(candidates):
        try:
            payload = client.call_tool(
                "get_candles", {"symbol": symbol, "interval": "4h", "limit": 500}
            )
        except (MoonXError, ToolError) as exc:
            last_error = str(exc)
            if index == 0 and len(candidates) > 1 and is_unknown_symbol_error(last_error):
                logging.info("%s : symbole %s refusé, essai en %sUSDT.", coin, symbol, coin)
                continue
            return None, last_error
        if log_shapes:
            shapes.record("get_candles", payload)
        parsed = parse_candles(payload)
        if not parsed.ok:
            _log_shape(f"get_candles {symbol}", payload)
            return None, parsed.error or "forme de bougies inattendue"
        state.setdefault("symbols", {})[coin] = symbol
        return parsed.value, None
    return None, last_error


def _trade_coin(
    client,
    state,
    cfg: Config,
    *,
    coin: str,
    candles: list[Candle] | None,
    candle_error: str | None,
    positions: list[LivePosition],
    capital: CapitalInfo | None,
    positions_meta: PositionsRead,
    description_min: float | None,
    latest: int,
    dry_run: bool,
    moment: int,
    shapes: ShapeLog,
    log_shapes: bool,
    lines: list[str],
    fail,
    sleeper: Sleeper,
    read_attempts: int,
) -> bool:
    """Retourne True si la crypto doit être réessayée (erreur technique)."""
    if candle_error or candles is None:
        lines.append(f"[{coin}] | bougies illisibles ({candle_error}). Aucun ordre.")
        return True
    closed_times = [candle.open_ms for candle in candles if is_candle_closed(candle.open_ms, moment)]
    if not closed_times or max(closed_times) != latest:
        lines.append(f"[{coin}] | bougies pas alignées sur la dernière clôture 4h. Aucun ordre.")
        fail(f"{coin} : horodatage 4h différent des autres cryptos. Aucun ordre.")
        return True
    analysis, analysis_error = _analyze(candles, moment)
    if analysis_error or analysis is None:
        lines.append(f"[{coin}] | indicateurs refusés ({analysis_error}). Aucun ordre.")
        fail(f"{coin} : {analysis_error}")
        return True

    review = state.get("pending_close_reviews", {}).get(coin)
    if isinstance(review, dict):
        resolved = _resolve_review(
            client, state, coin, review, shapes, log_shapes, lines, fail, cfg.journal_path.parent
        )
        if not resolved:
            lines.append(coin_line(
                coin, analysis.close, analysis.ema50, analysis.ema200, _TREND_FR[analysis.trend],
                analysis.atr, analysis.distance, "En attente", bool(state.get("stop_blocks", {}).get(coin)),
                "Rien",
            ))
            lines.append(f"{coin} : motif de la dernière sortie encore inconnu, pas de nouvel ordre.")
            return True

    manual = _manual_on_coin(state, positions, coin)
    tracked = state.get("positions", {}).get(coin)
    position_side = tracked.get("side") if isinstance(tracked, dict) else None
    if manual:
        identifiants = ", ".join(position.position_id for position in manual)
        lines.append(coin_line(
            coin, analysis.close, analysis.ema50, analysis.ema200, _TREND_FR[analysis.trend],
            analysis.atr, analysis.distance, "Manuelle", bool(state.get("stop_blocks", {}).get(coin)),
            "Rien",
        ))
        lines.append(
            f"{coin} : position manuelle détectée ({identifiants}), crypto ignorée. "
            "Aucun ordre, aucun stop modifié."
        )
        logging.info("%s : position manuelle %s, crypto ignorée.", coin, identifiants)
        return False

    if isinstance(tracked, dict) and position_side not in {"long", "short", None}:
        fail(f"{coin} : sens enregistré illisible. Aucun ordre.")
        return True

    decision = decide(
        analysis.trend,  # type: ignore[arg-type]
        position_side,
        state.get("stop_blocks", {}).get(coin),
        manual=False,
    )
    action_label = {"rien": "Rien", "ouvrir": "Ouverture", "retourner": "Retournement", "ignorer_manuel": "Rien"}[
        decision.action
    ]
    if decision.action == "ouvrir":
        # L'action affichée passe à Rien si l'ordre est finalement sauté.
        action_label = "Ouverture"
    lines.append(coin_line(
        coin, analysis.close, analysis.ema50, analysis.ema200, _TREND_FR[analysis.trend],
        analysis.atr, analysis.distance,
        _SIDE_FR.get(position_side, "Aucune"),
        bool(state.get("stop_blocks", {}).get(coin)),
        action_label if decision.action != "rien" else "Rien",
    ))

    if decision.action == "rien":
        logging.info("%s : %s", coin, decision.reason)
        if isinstance(tracked, dict) and position_side in {"long", "short"}:
            _trail_position(
                client, state, coin, tracked, candles, analysis, moment, dry_run, lines, fail, cfg.journal_path.parent
            )
            _offer_partial_tp(
                client,
                state,
                cfg,
                coin,
                tracked,
                analysis.atr,
                analysis.close,
                description_min,
                dry_run,
                lines,
                fail,
            )
        return False

    if decision.action == "retourner" and isinstance(tracked, dict):
        closed_ok = _close_for_reversal(
            client, state, coin, tracked, positions, dry_run, shapes, log_shapes, lines, fail, cfg.journal_path.parent
        )
        if not closed_ok:
            return True
        position_side = None

    if decision.open_side is None:
        return False
    if decision.clear_block:
        state.get("stop_blocks", {}).pop(coin, None)
        logging.info("%s : blocage levé, la tendance a croisé dans l'autre sens.", coin)
    if capital is None:
        lines.append(f"{coin}, Décision Sauté : capital illisible")
        return True
    if positions_meta.margin_unknown:
        lines.append(sizing_line(coin, None, None, "Sauté : marge"))
        lines.append(f"{coin} : marge d'une position du compte illisible, plafond 80 % invérifiable.")
        fail(f"{coin} : marge illisible sur le compte, ouverture sautée.")
        return True
    opened = _open_new(
        client, state, cfg, coin, decision.open_side, analysis, capital, positions,
        description_min, dry_run, shapes, log_shapes, lines, fail, sleeper, read_attempts,
    )
    return opened == "retry"


def _analyze(candles: list[Candle], now_ms: int) -> tuple[Analysis | None, str | None]:
    closed = [candle for candle in candles if is_candle_closed(candle.open_ms, now_ms)]
    if len(closed) < 200:
        return None, f"seulement {len(closed)} bougies closes, 200 minimum pour l'EMA200"
    closes = [candle.close for candle in closed]
    try:
        ema50 = ema_last(closes, 50)
        ema200 = ema_last(closes, 200)
        atr = atr_wilder([candle.high for candle in closed], [candle.low for candle in closed], closes, 20)
    except ValueError as exc:
        return None, str(exc)
    last = closed[-1]
    if last.close <= 0 or atr <= 0:
        return None, "ATR ou clôture nulle : pas d'ordre"
    distance = 4.0 * atr / last.close
    return Analysis(last.close, ema50, ema200, atr, distance, trend_from_emas(ema50, ema200), last.open_ms), None


def _resolve_review(client, state, coin, review, shapes, log_shapes, lines, fail, logs_dir) -> bool:
    tracked = review.get("tracked") if isinstance(review.get("tracked"), dict) else {}
    pid = review.get("positionId")
    outcome, trade = _find_trade(client, str(pid), shapes, log_shapes)
    if outcome != "found" or trade is None:
        return False
    was_stop = exit_was_stop(tracked.get("side", ""), trade.exit_price, tracked.get("sl"), trade.status)
    if was_stop is None:
        return False
    state["pending_close_reviews"].pop(coin, None)
    if was_stop:
        state["stop_blocks"][coin] = tracked.get("side")
        lines.append(close_line(coin, "Stop", trade.realized_pnl))
        _complete_csv(logs_dir, str(pid), "Stop", trade)
    else:
        lines.append(close_line(coin, "Sortie hors stop", trade.realized_pnl))
        _complete_csv(logs_dir, str(pid), "autre", trade)
    return True


def _close_for_reversal(client, state, coin, tracked, positions, dry_run, shapes, log_shapes, lines, fail, logs_dir) -> bool:
    pid = tracked.get("positionId")
    if not isinstance(pid, str):
        fail(f"{coin} : clôture impossible, positionId illisible")
        return False
    if dry_run:
        lines.append(close_line(coin, "Inversion", None))
        lines.append(f"{coin} : SIMULATION, clôture non envoyée")
        positions[:] = [position for position in positions if position.position_id != pid]
        return True
    error = close_full(client, pid, dry_run=False)
    if error:
        _note_order(logs_dir, coin, "cloture", None, "erreur")
        fail(f"{coin} : clôture d'inversion refusée ({error}). Pas d'ouverture dans l'autre sens.")
        return False
    live, read_error = _positions_now(client)
    if read_error or live is None or any(position.position_id == pid for position in live):
        fail(f"{coin} : clôture non confirmée. Pas d'ouverture dans l'autre sens.")
        return False
    outcome, trade = _find_trade(client, pid, shapes, log_shapes)
    pnl = trade.realized_pnl if outcome == "found" and trade is not None else None
    state["positions"].pop(coin, None)
    positions[:] = [position for position in positions if position.position_id != pid]
    lines.append(close_line(coin, "Inversion", pnl))
    _note_order(logs_dir, coin, "cloture", trade.exit_price if trade is not None else None, "OK")
    _complete_csv(logs_dir, pid, "Inversion", trade)
    return True


def _open_new(
    client,
    state,
    cfg: Config,
    coin: str,
    side: str,
    analysis: Analysis,
    capital: CapitalInfo,
    positions: list[LivePosition],
    description_min: float | None,
    dry_run: bool,
    shapes: ShapeLog,
    log_shapes: bool,
    lines: list[str],
    fail,
    sleeper: Sleeper,
    read_attempts: int,
) -> str:
    symbol = state.get("symbols", {}).get(coin)
    if not isinstance(symbol, str) or not symbol:
        fail(f"{coin} : symbole MoonX non confirmé. Aucun ordre.")
        return "retry"
    minimum = _minimum_for(coin, state, cfg.min_notional, description_min)
    budget, budget_error = _margin_budget(capital, positions)
    if budget is None:
        lines.append(sizing_line(coin, None, minimum, "Sauté : marge"))
        fail(f"{coin} : {budget_error}")
        return "retry"
    sizing = size_position(capital.total, cfg.risk, analysis.distance, minimum, budget)
    if sizing.action != "open" or sizing.notional is None or sizing.margin is None or sizing.leverage is None:
        lines.append(sizing_line(coin, sizing.target_notional, minimum, sizing.decision))
        lines.append(f"{coin} : {sizing.detail}")
        log = logging.warning if sizing.decision == "Sauté : minimum illisible" else logging.info
        log("%s : %s (%s)", coin, sizing.decision, sizing.detail)
        return "no"

    fitted = _fit_amounts(sizing.notional, sizing.leverage, budget, minimum or 0.0)
    if fitted is None:
        lines.append(sizing_line(coin, sizing.target_notional, minimum, "Sauté : marge"))
        lines.append(f"{coin} : la marge arrondie passe sous le minimum.")
        return "no"
    notional, margin = fitted
    decision_label = sizing.decision
    if notional + 0.05 < sizing.notional and decision_label == "Normal":
        decision_label = "Réduit : marge"

    price, price_error = _fetch_price(client, symbol, shapes, log_shapes)
    if price_error or price is None:
        lines.append(sizing_line(coin, sizing.target_notional, minimum, decision_label))
        fail(f"{coin} : prix live illisible ({price_error}). Ordre non envoyé.")
        return "retry"
    try:
        provisional = round_price(stop_price(side, price, analysis.distance))
    except ValueError as exc:
        fail(f"{coin} : {exc}. Ordre non envoyé.")
        return "retry"
    if not stop_is_valid(side, price, provisional):
        fail(f"{coin} : stop {provisional} invalide. Ordre non envoyé.")
        return "retry"

    lines.append(sizing_line(coin, sizing.target_notional, minimum, decision_label))
    if dry_run:
        lines.append(order_line(
            coin, _SIDE_FR[side], price, provisional, sizing.leverage, margin, notional, notional * analysis.distance
        ))
        lines.append(f"{coin} : SIMULATION, ordre non envoyé")
        return "no"

    known_ids = {position.position_id for position in positions}
    state["pending_open"] = {
        "coin": coin,
        "side": side,
        "D": analysis.distance,
        "leverage": sizing.leverage,
        "margin": margin,
        "notional": notional,
        "known_position_ids": sorted(known_ids),
        "created_at": _utc_now(),
    }
    save_state(cfg.state_path, state)
    result = open_protected(
        client,
        symbol=symbol,
        coin=coin,
        side=side,
        margin=margin,
        leverage=sizing.leverage,
        distance=analysis.distance,
        reference_price=price,
        known_ids=known_ids,
        notional=notional,
        dry_run=False,
        sleeper=sleeper,
        read_attempts=read_attempts,
    )
    if result.learned_min is not None and result.status == "error":
        state["min_notionals"][coin] = result.learned_min
        logging.error(
            "%s : minimum de notionnel appris dans l'erreur MoonX : %s USDT. Second essai seulement si la règle l'autorise.",
            coin,
            fmt_num(result.learned_min),
        )
        resized = size_position(capital.total, cfg.risk, analysis.distance, result.learned_min, budget)
        refit = None
        if resized.action == "open" and resized.notional and resized.leverage and resized.margin:
            refit = _fit_amounts(resized.notional, resized.leverage, budget, result.learned_min)
        if refit is not None and resized.leverage is not None:
            notional, margin = refit
            lines.append(sizing_line(coin, resized.target_notional, result.learned_min, resized.decision))
            state["pending_open"] = {
                "coin": coin,
                "side": side,
                "D": analysis.distance,
                "leverage": resized.leverage,
                "margin": margin,
                "notional": notional,
                "known_position_ids": sorted(known_ids),
                "created_at": _utc_now(),
            }
            save_state(cfg.state_path, state)
            result = open_protected(
                client,
                symbol=symbol,
                coin=coin,
                side=side,
                margin=margin,
                leverage=resized.leverage,
                distance=analysis.distance,
                reference_price=price,
                known_ids=known_ids,
                notional=notional,
                dry_run=False,
                sleeper=sleeper,
                read_attempts=read_attempts,
            )
    state["pending_open"] = None
    _store_open_result(state, coin, result, lines, fail)
    if result.status == "opened" and result.position is not None:
        lines.append(order_line(
            coin,
            _SIDE_FR[side],
            float(result.position["entry"]),
            float(result.position["sl"]),
            int(result.position["leverage"]),
            float(result.position["margin"]),
            float(result.position["notional"]),
            float(result.position["notional"]) * analysis.distance,
        ))
        positions.append(
            LivePosition(
                position_id=str(result.position["positionId"]),
                coin=coin,
                symbol=symbol,
                side=side,  # type: ignore[arg-type]
                entry=float(result.position["entry"]),
                margin=float(result.position["margin"]),
                leverage=float(result.position["leverage"]),
                stop_loss=float(result.position["sl"]),
            )
        )
        result.position["atr_signal"] = analysis.atr
        _remember_open(cfg.journal_path.parent, coin, result.position)
        _offer_partial_tp(
            client,
            state,
            cfg,
            coin,
            result.position,
            analysis.atr,
            float(result.position["entry"]),
            description_min,
            dry_run,
            lines,
            fail,
        )
        save_state(cfg.state_path, state)
        return "no"
    if result.status == "error":
        _note_order(cfg.journal_path.parent, coin, "ouverture", price, "erreur")
        return "retry"
    return "no"


def _store_open_result(state, coin: str, result, lines: list[str], fail) -> None:
    for line in result.journal:
        lines.append(line)
    if result.status == "opened" and result.position is not None:
        state["positions"][coin] = result.position
        logging.info(result.message)
        return
    if result.status == "closed_unprotected":
        state["positions"].pop(coin, None)
        logging.error(result.message)
        fail(result.message)
        return
    if result.status == "error":
        if result.position is not None:
            merged = dict(result.position)
            merged.setdefault("coin", coin)
            merged["sl_confirmed"] = False
            state["positions"][coin] = merged
        logging.error(result.message)
        fail(result.message)
        return
    if result.status == "skipped":
        logging.error(result.message)
        fail(result.message)


def _fit_amounts(notional: float, leverage: int, budget: float, minimum: float) -> tuple[float, float] | None:
    margin = round_usdt(notional / leverage)
    steps = 0
    while margin > budget + 1e-9 and margin >= 0.01 and steps < 100000:
        margin = round_usdt(margin - 0.01)
        steps += 1
    effective = round_usdt(margin * leverage)
    if margin < 0.01 or effective + 1e-9 < minimum:
        return None
    return effective, margin


def _margin_budget(capital: CapitalInfo, positions: list[LivePosition]) -> tuple[float | None, str | None]:
    used = 0.0
    for position in positions:
        if position.margin is None:
            return None, "marge d'au moins une position illisible, plafond 80 % invérifiable"
        used += position.margin
    budget = 0.80 * capital.total - used
    if capital.unified_futures_available is not None:
        logging.info(
            "Budget de marge = min(80 %% du capital − marges, disponible unifié futures %s).",
            fmt_num(capital.unified_futures_available),
        )
        budget = min(budget, capital.unified_futures_available)
    elif capital.free_margin is not None:
        budget = min(budget, capital.free_margin)
        logging.info("Budget de marge plafonné par la marge libre futures %s.", fmt_num(capital.free_margin))
    else:
        logging.info("Marge libre absente : plafond retenu = 80 %% du capital moins les marges déjà engagées.")
    return budget, None


def _minimum_for(coin: str, state: dict, configured: float | None, published: float | None) -> float | None:
    learned = state.get("min_notionals", {}).get(coin)
    if isinstance(learned, (int, float)) and learned > 0:
        return float(learned)
    if configured is not None:
        return configured
    return published


def _fetch_price(client, symbol: str, shapes: ShapeLog, log_shapes: bool):
    try:
        payload = client.call_tool("get_price", {"symbol": symbol})
    except (MoonXError, ToolError) as exc:
        return None, str(exc)
    if log_shapes:
        shapes.record("get_price", payload)
    parsed = parse_price(payload)
    if not parsed.ok:
        _log_shape(f"get_price {symbol}", payload)
        return None, parsed.error
    return parsed.value, None


def _positions_now(client) -> tuple[list[LivePosition] | None, str | None]:
    try:
        payload = client.call_tool("list_futures_positions", {"mode": "futures"})
    except (MoonXError, ToolError) as exc:
        return None, str(exc)
    parsed = parse_positions(payload)
    if not parsed.ok:
        return None, parsed.error
    return parsed.positions, None


def _manual_coins(state: dict, positions: list[LivePosition]) -> set[str]:
    ours = _our_ids(state)
    coins = set()
    for position in positions:
        if position.coin and position.position_id not in ours:
            coins.add(position.coin)
    return coins


def _manual_on_coin(state: dict, positions: list[LivePosition], coin: str) -> list[LivePosition]:
    ours = _our_ids(state)
    return [
        position
        for position in positions
        if position.coin == coin and position.position_id not in ours
    ]


def _our_ids(state: dict) -> set[str]:
    """Identifiants ouverts par le bot. Les ids déjà présents avant un ordre restent manuels."""
    ids: set[str] = set()
    for tracked in state.get("positions", {}).values():
        if isinstance(tracked, dict) and isinstance(tracked.get("positionId"), str):
            ids.add(tracked["positionId"])
    for review in state.get("pending_close_reviews", {}).values():
        if isinstance(review, dict) and isinstance(review.get("positionId"), str):
            ids.add(review["positionId"])
    return ids


def _finish(cfg, state, shapes: ShapeLog, log_shapes, errors, safety_lines, strategy_lines, latest, dry_run, moment) -> CycleResult:
    if log_shapes and shapes.entries:
        for name, entry in shapes.entries.items():
            logging.info("Forme %s : %s", name, json.dumps(entry.get("forme"), ensure_ascii=False))
        document = shapes.as_dict()
        document["genere_le"] = _utc_now()
        cfg.shapes_path.parent.mkdir(parents=True, exist_ok=True)
        cfg.shapes_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        state["shapes_logged"] = True
        logging.info("Formes du premier passage enregistrées dans logs/formes-premier-run.json")
    heading = now_heading()
    mode = "simulation" if dry_run else "réel"
    if safety_lines:
        append_section(cfg.journal_path, f"{heading} — contrôle de sécurité ({mode})", safety_lines)
    if strategy_lines:
        append_section(cfg.journal_path, f"{heading} — run stratégie ({mode})", strategy_lines)
    code = _exit_code(state, errors, latest)
    logging.info("Fin du passage. Code %s. Erreurs : %s.", code, len(errors))
    return CycleResult(code, safety_lines, strategy_lines)


def _exit_code(state: dict, errors: list[str], candle_ts: int | None) -> int:
    if not errors:
        return 0
    bucket = candle_ts if candle_ts is not None else state.get("last_processed_4h_candle_ts")
    if state.get("alert_candle_ts") != bucket:
        state["alert_candle_ts"] = bucket
        state["alerted_error_keys"] = []
    fresh = False
    keys = state.setdefault("alerted_error_keys", [])
    for error in errors:
        digest = hashlib.sha256(error.encode("utf-8")).hexdigest()[:16]
        if digest not in keys:
            keys.append(digest)
            fresh = True
    if not fresh:
        logging.warning(
            "Ces erreurs ont déjà été signalées pour cette bougie. "
            "Pas d'autre échec du workflow tant que la situation ne change pas."
        )
    return 1 if fresh else 0


def _log_shape(label: str, payload: Any) -> None:
    logging.error("Forme inattendue (%s) : %s", label, json.dumps(describe_shape(payload), ensure_ascii=False))


def _fmt_ms(value: int | None) -> str:
    if not isinstance(value, (int, float)):
        return "inconnue"
    return datetime.fromtimestamp(float(value) / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_history(cfg: Config, action) -> None:
    try:
        action(History(cfg.journal_path.parent))
    except Exception as exc:
        logging.error("Historique non écrit : %s", exc)


def _note_order(logs_dir, coin: str, kind: str, price: float | None, result: str) -> None:
    try:
        History(logs_dir).record_order(_utc_now(), coin, kind, price, result)
    except Exception as exc:
        logging.error("Ordre non journalisé : %s", exc)


def _complete_csv(logs_dir, position_id: str, reason: str, trade: ClosedTrade | None) -> None:
    try:
        History(logs_dir).complete_trade(
            position_id,
            _utc_now(),
            None if trade is None else trade.exit_price,
            reason,
            None if trade is None else trade.realized_pnl,
            None if trade is None else trade.fees,
        )
    except Exception as exc:
        logging.error("Trade non complété dans l'historique : %s", exc)


def _remember_open(logs_dir, coin: str, tracked: dict) -> None:
    try:
        history = History(logs_dir)
        entry = tracked.get("entry")
        sl = tracked.get("sl")
        notional = tracked.get("notional")
        distance = tracked.get("D")
        risk = None
        if isinstance(notional, (int, float)) and isinstance(distance, (int, float)):
            risk = float(notional) * float(distance)
        history.upsert_open_trade(
            {
                "position_id": tracked.get("positionId"),
                "crypto": coin,
                "sens": tracked.get("side") or "",
                "ouverture_utc": tracked.get("opened_at") or _utc_now(),
                "prix_entree": entry if isinstance(entry, (int, float)) else "",
                "levier": tracked.get("leverage") or "",
                "marge": tracked.get("margin") if isinstance(tracked.get("margin"), (int, float)) else "",
                "notionnel": notional if isinstance(notional, (int, float)) else "",
                "sl_initial": tracked.get("initial_sl") if isinstance(tracked.get("initial_sl"), (int, float)) else sl,
                "risque_usdt": risk if risk is not None else "",
                "d_pct": float(distance) * 100 if isinstance(distance, (int, float)) else "",
            }
        )
        if isinstance(entry, (int, float)):
            history.record_order(str(tracked.get("opened_at") or _utc_now()), coin, "ouverture", float(entry), "OK")
        if isinstance(sl, (int, float)):
            history.record_order(str(tracked.get("opened_at") or _utc_now()), coin, "pose_sl", float(sl), "OK")
    except Exception as exc:
        logging.error("Ouverture non journalisée : %s", exc)


def _write_equity(cfg: Config, capital: CapitalInfo | None, positions: list[LivePosition], four_hour: bool, moment: int) -> None:
    if capital is None:
        return
    margins = [position.margin for position in positions]
    margin_used = None if any(value is None for value in margins) else sum(value or 0 for value in margins)
    unrealized = None
    if capital.components and isinstance(capital.components.get("unrealized_pnl"), (int, float)):
        unrealized = float(capital.components["unrealized_pnl"])
    available = capital.unified_futures_available if capital.unified_futures_available is not None else capital.free_margin
    stamp = datetime.fromtimestamp(moment / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        History(cfg.journal_path.parent).record_equity(
            stamp,
            capital.total,
            available,
            margin_used,
            unrealized,
            len(positions),
            four_hour=four_hour,
        )
    except Exception as exc:
        logging.error("Equity non écrite : %s", exc)


def _init_trail_fields(tracked: dict, observed: list[float]) -> None:
    if not isinstance(tracked.get("initial_sl"), (int, float)) and isinstance(tracked.get("sl"), (int, float)):
        tracked["initial_sl"] = float(tracked["sl"])
    if not isinstance(tracked.get("best_close"), (int, float)) and isinstance(tracked.get("entry"), (int, float)):
        tracked["best_close"] = float(tracked["entry"])
        if len(observed) == 1 and observed[0] > 0:
            tracked["sl"] = float(observed[0])


def _send_stop(client, position_id: str, price: float) -> bool:
    try:
        client.call_tool(
            "set_futures_tp_sl",
            {"positionId": position_id, "stopLossPrice": price, "stopLossCloseFraction": 100},
        )
    except (MoonXError, ToolError):
        return False
    return True


def _active_stops(client, position_id: str) -> list[float] | None:
    try:
        payload = client.call_tool("list_futures_tp_sl_orders", {"status": "active"})
    except (MoonXError, ToolError):
        return None
    parsed = parse_stop_orders(payload)
    if not parsed.ok:
        return None
    return [order.stop_loss for order in parsed.orders if order.position_id == position_id and order.stop_loss is not None]


def _exactly_one(prices: list[float], expected: float) -> bool:
    return len(prices) == 1 and prices_match(expected, prices[0])


def _opened_ms(value: object) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(parsed.timestamp() * 1000)


def _closes_since(candles: list[Candle], opened_ms: int | None, now_ms: int) -> list[float]:
    closes: list[float] = []
    for candle in candles:
        close_ms = candle.open_ms + FOUR_H_MS
        if close_ms > now_ms:
            continue
        if opened_ms is not None and close_ms < opened_ms:
            continue
        closes.append(candle.close)
    return closes


def _live_notional(position: LivePosition) -> float | None:
    if position.margin is None or position.leverage is None or position.leverage == 0:
        return None
    return float(position.margin) * float(position.leverage)


def _triggered_tp_ids(client) -> set[str]:
    try:
        payload = client.call_tool(
            "list_futures_tp_sl_orders", {"status": "triggered", "limit": 50}
        )
    except (MoonXError, ToolError):
        return set()
    if not isinstance(payload, list):
        rows = payload.get("orders") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            rows = payload if isinstance(payload, list) else []
    else:
        rows = payload
    found: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").strip().lower()
        if status not in {"triggered", "filled"}:
            continue
        kind = " ".join(
            str(row.get(key) or "") for key in ("type", "orderType", "kind")
        ).lower()
        if "take" not in kind and kind.strip() not in {"tp", "takeprofit"} and "profit" not in kind:
            continue
        pid = row.get("positionId")
        if isinstance(pid, str) and pid:
            found.add(pid)
    return found


def _partial_fill_details(client, position_id: str):
    try:
        payload = client.call_tool(
            "get_futures_trade_history", {"limit": 50, "offset": 0, "mode": "futures"}
        )
    except (MoonXError, ToolError):
        return None
    parsed = parse_trade_history(payload)
    if not parsed.ok:
        return None
    for trade in parsed.value:
        status = (trade.status or "").lower()
        if trade.position_id == position_id and status in {"partially_closed", "partial"}:
            return trade
    return None


def _watch_partial_fills(client, state, positions, dry_run, lines, fail, logs_dir) -> None:
    """Repère une moitié déjà sortie et serre le stop au prix d'entrée, sans le relâcher."""
    by_id = {position.position_id: position for position in positions}
    triggered = _triggered_tp_ids(client)
    for coin, tracked in list(state.get("positions", {}).items()):
        if not isinstance(tracked, dict) or tracked.get("tp_breakeven_fait"):
            continue
        pid = tracked.get("positionId")
        if not isinstance(pid, str):
            continue
        live = by_id.get(pid)
        live_notional = _live_notional(live) if live is not None else None
        tracked_notional = tracked.get("notional")
        halved = size_roughly_halved(
            float(tracked_notional) if isinstance(tracked_notional, (int, float)) else None,
            live_notional,
        )
        filled = pid in triggered or (bool(tracked.get("tp_placed")) and halved)
        if not filled and not tracked.get("tp_partiel_pris"):
            continue
        if not tracked.get("tp_partiel_pris"):
            tracked["tp_partiel_pris"] = True
            tracked["tp_placed"] = True
            exit_price = tracked.get("tp_price")
            pnl = None
            fees = None
            detail = _partial_fill_details(client, pid)
            if detail is not None:
                exit_price = detail.exit_price or exit_price
                pnl = detail.realized_pnl
                fees = detail.fees
            lines.append(
                f"{coin}, TP partiel exécuté, moitié sortie"
                + (f" à {fmt_num(float(exit_price))}" if isinstance(exit_price, (int, float)) else "")
            )
            try:
                History(logs_dir).record_partial_exit(
                    pid,
                    coin,
                    str(tracked.get("side") or ""),
                    str(tracked.get("opened_at") or ""),
                    float(exit_price) if isinstance(exit_price, (int, float)) else None,
                    _utc_now(),
                    float(pnl) if isinstance(pnl, (int, float)) else None,
                    float(fees) if isinstance(fees, (int, float)) else None,
                    float(tracked_notional) / 2 if isinstance(tracked_notional, (int, float)) else None,
                )
                History(logs_dir).record_order(
                    _utc_now(), coin, "tp_partiel_rempli",
                    float(exit_price) if isinstance(exit_price, (int, float)) else None,
                    "OK",
                )
            except Exception as exc:
                logging.error("Sortie partielle non journalisée : %s", exc)
        side = tracked.get("side")
        entry = tracked.get("entry")
        current = tracked.get("sl")
        if side not in {"long", "short"} or not isinstance(entry, (int, float)) or not isinstance(current, (int, float)):
            continue
        target = breakeven_stop(side, float(current), float(entry))
        if target is None:
            tracked["tp_breakeven_fait"] = True
            continue
        if dry_run:
            lines.append(
                f"SIMULATION — {coin}, SL au seuil de rentabilité {fmt_num(target)} (actuel {fmt_num(float(current))})"
            )
            continue
        if not _send_stop(client, pid, target):
            _note_order(logs_dir, coin, "deplacement_sl", target, "erreur")
            fail(f"{coin} : stop au seuil de rentabilité non envoyé, SL {fmt_num(float(current))} conservé.")
            continue
        prices = _active_stops(client, pid)
        if prices is None or not any(prices_match(target, price) for price in prices):
            _send_stop(client, pid, float(current))
            _note_order(logs_dir, coin, "deplacement_sl", target, "erreur")
            fail(f"{coin} : seuil de rentabilité non confirmé, ancien SL conservé.")
            continue
        tracked["sl"] = target
        tracked["sl_updated_at"] = _utc_now()
        tracked["tp_breakeven_fait"] = True
        _note_order(logs_dir, coin, "deplacement_sl", target, "OK")
        lines.append(f"{coin}, SL au seuil de rentabilité {fmt_num(target)}")


def _offer_partial_tp(client, state, cfg, coin, tracked, atr, price, description_min, dry_run, lines, fail) -> None:
    if tracked.get("tp_partiel_pris") or tracked.get("tp_placed") or tracked.get("tp_depasse"):
        return
    side = tracked.get("side")
    entry = tracked.get("entry")
    current_sl = tracked.get("sl")
    notional = tracked.get("notional")
    if side not in {"long", "short"} or not isinstance(entry, (int, float)):
        return
    if not isinstance(current_sl, (int, float)) or float(current_sl) <= 0:
        return
    minimum = _minimum_for(coin, state, cfg.min_notional, description_min)
    notion = float(notional) if isinstance(notional, (int, float)) else None
    if not half_clears_minimum(notion, minimum):
        lines.append(f"{coin}, TP partiel sauté : moitié sous le minimum")
        logging.info("%s : TP partiel sauté : moitié sous le minimum.", coin)
        return
    signal_atr = tracked.get("atr_signal")
    used_atr = float(signal_atr) if isinstance(signal_atr, (int, float)) and signal_atr > 0 else float(atr)
    tp = partial_tp_price(side, float(entry), used_atr)
    if tp is None:
        return
    if price_passed_tp(side, float(price), tp):
        tracked["tp_depasse"] = True
        lines.append(f"{coin}, TP partiel non posé : le cours a déjà dépassé {fmt_num(tp)}")
        return
    tracked["tp_price"] = tp
    tracked["atr_signal"] = used_atr
    if dry_run:
        lines.append(f"SIMULATION — {coin}, TP partiel {fmt_num(tp)}, fraction 50 %")
        return
    try:
        client.call_tool(
            "set_futures_tp_sl",
            {
                "positionId": tracked.get("positionId"),
                "stopLossPrice": float(current_sl),
                "takeProfitPrice": tp,
                "takeProfitCloseFraction": 50,
            },
        )
    except (MoonXError, ToolError) as exc:
        _note_order(cfg.journal_path.parent, coin, "tp_partiel", tp, "erreur")
        fail(f"{coin} : take-profit partiel refusé ({exc}). Stop inchangé.")
        return
    stops = _active_stops(client, str(tracked.get("positionId")))
    if stops is None or not any(prices_match(float(current_sl), item) for item in stops):
        restored = _send_stop(client, str(tracked.get("positionId")), float(current_sl))
        _note_order(cfg.journal_path.parent, coin, "tp_partiel", tp, "erreur")
        if not restored:
            fail(f"{coin} : le take-profit a été envoyé mais le stop n'est plus confirmé.")
        else:
            fail(f"{coin} : take-profit posé, stop d'origine reposé car il n'était plus visible.")
        return
    tracked["tp_placed"] = True
    _note_order(cfg.journal_path.parent, coin, "tp_partiel", tp, "OK")
    lines.append(f"{coin}, TP partiel posé {fmt_num(tp)}, fraction 50 %")
    logging.info("%s : take-profit partiel posé à %s, stop laissé à %s.", coin, fmt_num(tp), fmt_num(float(current_sl)))


def _trail_position(client, state, coin, tracked, candles, analysis: Analysis, moment, dry_run, lines, fail, logs_dir) -> None:
    side = tracked.get("side")
    entry = tracked.get("entry")
    current = tracked.get("sl")
    if side not in {"long", "short"} or not isinstance(entry, (int, float)) or not isinstance(current, (int, float)):
        return
    if float(current) <= 0:
        return
    observed = _active_stops(client, str(tracked.get("positionId")))
    _init_trail_fields(tracked, observed or [])
    current = float(tracked.get("sl") or current)
    remembered = tracked.get("best_close")
    plan = plan_trail(
        side,
        float(entry),
        current,
        analysis.atr,
        _closes_since(candles, _opened_ms(tracked.get("opened_at")), moment),
        float(remembered) if isinstance(remembered, (int, float)) else None,
    )
    tracked["best_close"] = plan.best
    if plan.proposed_sl is None:
        return
    if dry_run:
        lines.append("SIMULATION — " + trail_line(coin, plan.current_sl, plan.proposed_sl, plan.best, analysis.atr))
        return
    sent = _send_stop(client, str(tracked.get("positionId")), plan.proposed_sl)
    confirmed = False
    if sent:
        prices = _active_stops(client, str(tracked.get("positionId")))
        confirmed = prices is not None and _exactly_one(prices, plan.proposed_sl)
        if not confirmed:
            _send_stop(client, str(tracked.get("positionId")), plan.current_sl)
    kept = kept_stop(plan.current_sl, plan.proposed_sl, sent, confirmed)
    tracked["sl"] = kept
    if kept == plan.proposed_sl:
        tracked["sl_updated_at"] = _utc_now()
        _note_order(logs_dir, coin, "deplacement_sl", plan.proposed_sl, "OK")
        lines.append(trail_line(coin, plan.current_sl, plan.proposed_sl, plan.best, analysis.atr))
        logging.info("%s : stop suiveur déplacé.", coin)
        return
    _note_order(logs_dir, coin, "deplacement_sl", plan.proposed_sl, "erreur")
    fail(f"{coin} : déplacement du stop non confirmé, ancien SL {fmt_num(plan.current_sl)} conservé.")
