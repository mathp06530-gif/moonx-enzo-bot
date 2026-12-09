"""Lecture stricte des réponses MoonX.

Si une valeur obligatoire est ambiguë ou absente, le résultat est refusé.
Le bot saute alors l'action au lieu de choisir un champ au hasard.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal

from bot.config import COINS
from bot.strategy import FOUR_H_MS

_NUMERIC = re.compile(r"-?\d+(?:\.\d+)?")
_MIN_NOTIONAL = re.compile(
    r"(?:min(?:imum)?\s+notional(?:\s+is|\s*[:=])?\s*"
    r"|notional\s+min(?:imum)?(?:\s+is|\s*[:=])?\s*)"
    r"(\d+(?:\.\d+)?)\s*usdt",
    re.IGNORECASE,
)
_UNKNOWN_SYMBOL = re.compile(
    r"unknown symbol|invalid symbol|symbol not found|symbole inconnu|"
    r"symbole invalide|unsupported symbol|not supported|no such symbol|"
    r"trading pair not|pair not found|unknown pair",
    re.IGNORECASE,
)


@dataclass
class ParseResult:
    ok: bool
    error: str | None = None
    # Charge utile typée selon l'appelant. None si ok est faux.
    value: Any = None


@dataclass
class CapitalInfo:
    total: float
    formula: str
    free_margin: float | None
    unified_futures_available: float | None
    futures_keys: list[str]
    # Détail chiffré quand le capital vient du solde unifié (journalisé tel quel).
    components: dict[str, Any] | None = None


@dataclass
class LivePosition:
    position_id: str
    coin: str | None
    symbol: str | None
    side: Literal["long", "short"] | None
    entry: float | None
    margin: float | None
    leverage: float | None
    stop_loss: float | None
    outside_universe: bool = False
    unreadable: bool = False
    reason: str = ""
    unrealized_pnl: float | None = None


@dataclass
class PositionsRead:
    ok: bool
    positions: list[LivePosition] = field(default_factory=list)
    error: str | None = None
    # Marge manquante sur au moins une position du périmètre : on n'ouvre rien.
    margin_unknown: bool = False


@dataclass
class Candle:
    open_ms: int
    open: float
    high: float
    low: float
    close: float


@dataclass
class StopOrder:
    position_id: str
    stop_loss: float | None
    unreadable: bool = False


@dataclass
class StopOrdersRead:
    ok: bool
    orders: list[StopOrder] = field(default_factory=list)
    error: str | None = None


@dataclass
class ClosedTrade:
    position_id: str | None
    coin: str | None
    side: Literal["long", "short"] | None
    exit_price: float | None
    realized_pnl: float | None
    status: str | None
    unreadable: bool = False
    fees: float | None = None


def as_number(value: Any) -> float | None:
    """Nombre JSON ou chaîne purement numérique. Un booléen n'est pas un nombre."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number):
            return None
        return number
    if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value.strip()):
        return float(value.strip())
    return None


def _keys(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        return sorted(str(key) for key in payload.keys())
    return []


def _agree(numbers: list[float], rel: float = 0.01, abs_tol: float = 0.05) -> bool:
    if len(numbers) <= 1:
        return True
    base = numbers[0]
    for other in numbers[1:]:
        if abs(base - other) > max(abs_tol, abs(base) * rel):
            return False
    return True


def _pick_agreeing(payload: dict, keys: tuple[str, ...], label: str) -> tuple[float | None, str | None]:
    found: list[tuple[str, float]] = []
    for key in keys:
        if key not in payload:
            continue
        number = as_number(payload.get(key))
        if number is None:
            return None, f"champ {label}.{key} présent mais illisible"
        found.append((key, number))
    if not found:
        return None, None
    if not _agree([value for _, value in found]):
        names = ", ".join(name for name, _ in found)
        return None, f"champs {label} contradictoires ({names})"
    return found[0][1], None


def coin_from_symbol(symbol: str) -> str | None:
    """BTC, BTCUSDT, BTC-USDT, BTC/USDT → BTC. Hors univers → None."""
    compact = re.sub(r"[\s\-_/\.]", "", symbol).upper()
    for suffix in ("USDT", "USD", "PERP"):
        if compact.endswith(suffix) and len(compact) > len(suffix):
            compact = compact[: -len(suffix)]
            break
    if compact in COINS:
        return compact
    return None


def is_unknown_symbol_error(message: str) -> bool:
    return bool(_UNKNOWN_SYMBOL.search(message or ""))


def parse_min_notional_text(text: str) -> float | None:
    """Extrait un minimum de notionnel explicite. Ignore « min 5 USDT margin » (degen)."""
    if not text:
        return None
    matches = [float(value) for value in _MIN_NOTIONAL.findall(text)]
    unique = {value for value in matches if value > 0}
    if len(unique) != 1:
        return None
    return unique.pop()


def _find_futures_wallet(payload: dict) -> tuple[dict | None, str | None]:
    candidates: list[tuple[str, dict]] = []
    for key in ("futures", "futuresWallet"):
        value = payload.get(key)
        if isinstance(value, dict):
            candidates.append((key, value))
    wallets = payload.get("wallets")
    if isinstance(wallets, dict) and isinstance(wallets.get("futures"), dict):
        candidates.append(("wallets.futures", wallets["futures"]))
    if not candidates:
        return None, None
    if len(candidates) > 1:
        # Plusieurs objets futures : on refuse, sauf s'ils portent les mêmes totaux.
        totals = []
        for _, wallet in candidates:
            info, error = _capital_from_wallet(wallet)
            if error or info is None:
                return None, "plusieurs objets futures et au moins un est illisible"
            totals.append(info.total)
        if not _agree(totals):
            return None, "plusieurs objets futures aux totaux différents"
    return candidates[0][1], None


_UNREALIZED_KEYS = ("unrealizedPnl", "unrealized_pnl", "unrealizedPnlUsdt", "unrealizedPNL")
_FREE_KEYS = ("freeMargin", "free_margin", "availableMargin")


def _capital_from_wallet(wallet: dict) -> tuple[CapitalInfo | None, str | None]:
    balance, balance_error = _pick_agreeing(wallet, ("balance",), "futures")
    if balance_error:
        return None, balance_error
    unrealized, unrealized_error = _pick_agreeing(wallet, _UNREALIZED_KEYS, "futures")
    if unrealized_error:
        return None, unrealized_error
    equity, equity_error = _pick_agreeing(wallet, ("equity",), "futures")
    if equity_error:
        return None, equity_error

    total: float | None = None
    formula: str | None = None
    if balance is not None and unrealized is not None:
        total = balance + unrealized
        formula = "futures.balance + futures.unrealizedPnl"
    elif equity is not None and balance is None and unrealized is None:
        total = equity
        formula = "futures.equity (seul total explicite)"
    elif equity is not None and balance is not None and unrealized is None:
        return None, (
            "solde futures présent sans PnL latent, et equity aussi : "
            "impossible de savoir si equity inclut le PnL. Clés : " + ", ".join(_keys(wallet))
        )
    else:
        return None, (
            "capital futures introuvable. Il faut balance ET unrealizedPnl, "
            "ou equity seul. Clés : " + ", ".join(_keys(wallet))
        )

    if equity is not None and formula is not None and formula.startswith("futures.balance"):
        if not _agree([total, equity]):
            return None, (
                f"balance+PnL ({total}) et equity ({equity}) se contredisent. "
                "Capital refusé."
            )
        formula = "futures.balance + futures.unrealizedPnl (confirmé par equity)"

    free_margin, free_error = _pick_agreeing(wallet, _FREE_KEYS, "futures")
    if free_error:
        return None, free_error

    assert total is not None and formula is not None
    if total <= 0:
        return None, f"capital futures nul ou négatif via {formula}"
    return (
        CapitalInfo(
            total=total,
            formula=formula,
            free_margin=free_margin,
            unified_futures_available=None,
            futures_keys=_keys(wallet),
        ),
        None,
    )


def _unified_futures_available(payload: dict) -> tuple[float | None, str | None]:
    unified = payload.get("unifiedBalance")
    if unified is None:
        return None, None
    if not isinstance(unified, dict):
        return None, "unifiedBalance n'est pas un objet"
    available = unified.get("availableFor")
    if available is None:
        return None, None
    if isinstance(available, (int, float, str)):
        return None, "unifiedBalance.availableFor n'est pas ventilé par portefeuille : ignoré comme capital"
    if not isinstance(available, dict):
        return None, "unifiedBalance.availableFor illisible"
    if "futures" not in available:
        return None, None
    number = as_number(available.get("futures"))
    if number is None:
        return None, "unifiedBalance.availableFor.futures illisible"
    return number, None


def _near(left: float, right: float) -> bool:
    """Vrai si l'écart tient dans 5 centimes ou 0,1 % (arrondi d'affichage MoonX)."""
    scale = max(abs(left), abs(right), 1.0)
    return abs(left - right) <= max(0.05, scale * 0.001)


def sum_unrealized_pnl(positions: list[LivePosition]) -> tuple[float | None, str | None]:
    """Somme du PnL latent. Liste vide = 0. Une position sans champ lisible = refus."""
    total = 0.0
    missing: list[str] = []
    for position in positions:
        if position.unrealized_pnl is None:
            missing.append(position.position_id or position.symbol or "?")
        else:
            total += position.unrealized_pnl
    if missing:
        return None, (
            "PnL latent illisible sur les positions " + ", ".join(missing)
            + " : le capital unifié ne suppose pas zéro"
        )
    return total, None


def _capital_from_unified(
    payload: dict, positions: list[LivePosition] | None
) -> tuple[CapitalInfo | None, str | None]:
    """Capital d'un compte au solde unifié.

    Hypothèses, vérifiées sur le compte du propriétaire (décembre 2026) :
    - `unifiedBalance.total` est le solde cash USDT unique. Il n'inclut pas le PnL latent :
      on ajoute la somme lue sur les positions futures. Une liste vide vaut 0.
    - `spotBalances` est le même pot, pas un deuxième solde : on ne l'ajoute pas.
    - `futuresBalances.LOCKED_MARGIN` est la marge déjà dans les positions.
      Si elle vaut 0, ou si availableFor.futures + LOCKED_MARGIN ≈ total, le total
      la contient déjà et on ne l'ajoute pas. Si elle est positive et que
      availableFor.futures ≈ total, le total l'exclut et on l'ajoute.
      Si aucune des deux comparaisons ne tient, on refuse le capital.
    - Le plafond de marge des nouveaux ordres est `availableFor.futures`
      (pas le freeMargin du portefeuille forex, souvent à 0).
    """
    unified = payload.get("unifiedBalance")
    if not isinstance(unified, dict):
        return None, "unifiedBalance illisible"
    total = as_number(unified.get("total"))
    if total is None:
        return None, "unifiedBalance.total illisible"
    available_for = unified.get("availableFor")
    if not isinstance(available_for, dict) or "futures" not in available_for:
        return None, "unifiedBalance.availableFor.futures absent"
    available = as_number(available_for.get("futures"))
    if available is None:
        return None, "unifiedBalance.availableFor.futures illisible"
    balances = payload.get("futuresBalances")
    if not isinstance(balances, dict) or "LOCKED_MARGIN" not in balances:
        return None, (
            "futuresBalances.LOCKED_MARGIN absent : impossible de savoir si "
            "unifiedBalance.total inclut la marge bloquée"
        )
    locked = as_number(balances.get("LOCKED_MARGIN"))
    if locked is None or locked < 0:
        return None, "futuresBalances.LOCKED_MARGIN illisible"
    if positions is None:
        return None, "PnL latent inconnu : la liste des positions futures n'a pas été fournie"
    unrealized, unrealized_error = sum_unrealized_pnl(positions)
    if unrealized_error or unrealized is None:
        return None, unrealized_error or "PnL latent illisible"

    locked_inside_total = locked == 0 or _near(available + locked, total)
    locked_outside_total = locked > 0 and _near(available, total) and not _near(available + locked, total)
    if locked_outside_total:
        locked_added = locked
        assumption = (
            "unifiedBalance.total exclut la marge bloquée "
            "(availableFor.futures ≈ total alors que LOCKED_MARGIN > 0) : LOCKED_MARGIN ajouté. "
            "Hypothèse : total est le cash disponible, pas la marge déjà engagée, "
            "et il n'inclut pas le PnL latent."
        )
    elif locked_inside_total:
        locked_added = 0.0
        assumption = (
            "LOCKED_MARGIN non ajouté : marge bloquée nulle, ou déjà dans le total "
            "(availableFor.futures + LOCKED_MARGIN ≈ total). "
            "Hypothèse : total est le solde cash unifié, marge engagée comprise, "
            "sans le PnL latent (ajouté à part)."
        )
    else:
        return None, (
            f"impossible de savoir si unifiedBalance.total ({total}) inclut "
            f"LOCKED_MARGIN ({locked}) face à availableFor.futures ({available}). Capital refusé."
        )

    capital = total + unrealized + locked_added
    if capital <= 0:
        return None, f"capital unifié nul ou négatif ({capital})"
    formula = (
        f"unifiedBalance.total ({total}) + PnL latent ({unrealized}) "
        f"+ LOCKED_MARGIN ajouté ({locked_added}). {assumption}"
    )
    return (
        CapitalInfo(
            total=capital,
            formula=formula,
            free_margin=available,
            unified_futures_available=available,
            futures_keys=_keys(payload.get("futuresBalances")),
            components={
                "unified_total": total,
                "unrealized_pnl": unrealized,
                "locked_margin": locked,
                "locked_margin_added": locked_added,
                "available_for_futures": available,
                "assumption": assumption,
            },
        ),
        None,
    )


def parse_capital(payload: Any, positions: list[LivePosition] | None = None) -> ParseResult:
    if not isinstance(payload, dict):
        return ParseResult(False, "aperçu du compte : la réponse n'est pas un objet")
    unified = payload.get("unifiedBalance")
    if isinstance(unified, dict) and unified.get("enabled") is True:
        info, error = _capital_from_unified(payload, positions)
        if error or info is None:
            return ParseResult(False, error or "capital unifié illisible")
        return ParseResult(True, value=info)
    wallet, wallet_error = _find_futures_wallet(payload)
    if wallet_error:
        return ParseResult(False, wallet_error)
    if wallet is None:
        return ParseResult(
            False,
            "aucun objet futures (clés attendues : futures, futuresWallet ou wallets.futures). "
            f"Clés reçues : {', '.join(_keys(payload)) or '(aucune)'}",
        )
    info, error = _capital_from_wallet(wallet)
    if error or info is None:
        return ParseResult(False, error or "capital illisible")
    unified, unified_error = _unified_futures_available(payload)
    if unified_error and unified is None and "ignoré" not in (unified_error or ""):
        # Une forme cassée du unified balance n'empêche pas de lire le capital,
        # mais on refuse de l'utiliser comme plafond et on le signale.
        info = CapitalInfo(
            total=info.total,
            formula=info.formula,
            free_margin=info.free_margin,
            unified_futures_available=None,
            futures_keys=info.futures_keys,
        )
        info.formula += f" ; {unified_error}"
    else:
        info = CapitalInfo(
            total=info.total,
            formula=info.formula + (f" ; {unified_error}" if unified_error else ""),
            free_margin=info.free_margin,
            unified_futures_available=unified,
            futures_keys=info.futures_keys,
        )
    return ParseResult(True, value=info)


def _position_list(payload: Any) -> tuple[list | None, str | None]:
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict):
        return None, "positions : la réponse n'est ni une liste ni un objet"
    if "positions" in payload:
        rows = payload.get("positions")
        if not isinstance(rows, list):
            return None, "clé positions présente mais ce n'est pas une liste"
        return rows, None
    list_keys = [key for key, value in payload.items() if isinstance(value, list)]
    if len(list_keys) == 1:
        return payload[list_keys[0]], None
    if len(list_keys) == 0:
        return None, (
            "aucune liste de positions. Clés reçues : " + ", ".join(_keys(payload))
        )
    return None, (
        "plusieurs listes dans la réponse positions, aucune clé « positions ». Clés : "
        + ", ".join(list_keys)
    )


def _side(value: Any) -> Literal["long", "short"] | None:
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if key == "long":
        return "long"
    if key == "short":
        return "short"
    return None


def _parse_one_position(row: Any) -> LivePosition:
    if not isinstance(row, dict):
        return LivePosition("", None, None, None, None, None, None, None, unreadable=True, reason="position non objet")
    pid = row.get("positionId", row.get("id", row.get("_id")))
    if not isinstance(pid, str) or not pid.strip():
        return LivePosition(
            "",
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            unreadable=True,
            reason="position sans positionId lisible",
        )
    pid = pid.strip()
    symbol_value = row.get("symbol", row.get("coin", row.get("pair")))
    if not isinstance(symbol_value, str) or not symbol_value.strip():
        return LivePosition(
            pid, None, None, None, None, None, None, None, unreadable=True, reason="position sans symbole"
        )
    symbol = symbol_value.strip()
    coin = coin_from_symbol(symbol)
    side = _side(row.get("side"))
    if side is None:
        return LivePosition(
            pid,
            coin,
            symbol,
            None,
            None,
            None,
            None,
            None,
            unreadable=True,
            reason=f"sens illisible ({row.get('side')!r}) sur {symbol}",
        )
    entry, entry_error = _pick_agreeing(
        row, ("entryPrice", "entry_price", "avgEntryPrice", "openPrice", "entry"), "position"
    )
    margin, margin_error = _pick_agreeing(
        row, ("marginUsdt", "margin", "isolatedMargin", "initialMargin"), "position"
    )
    leverage, leverage_error = _pick_agreeing(row, ("leverage",), "position")
    notional, notional_error = _pick_agreeing(
        row, ("notionalUsdt", "notional", "positionValue"), "position"
    )
    if margin is None and not margin_error and notional is not None and leverage not in (None, 0):
        if leverage_error or notional_error or leverage <= 0:
            margin_error = margin_error or notional_error or leverage_error
        else:
            margin = notional / leverage
    stop, stop_error = _stop_from_position(row)
    unrealized, unrealized_error = _pick_agreeing(row, _UNREALIZED_KEYS, "position")
    reason_parts = [
        part
        for part in (entry_error, margin_error, leverage_error, notional_error, stop_error, unrealized_error)
        if part
    ]
    # Une contradiction sur le prix d'entrée ou le stop rend la position illisible :
    # on ne sait plus si on peut l'ignorer ou la protéger.
    unreadable = bool(entry_error or stop_error)
    return LivePosition(
        position_id=pid,
        coin=coin,
        symbol=symbol,
        side=side,
        entry=None if entry_error else entry,
        margin=None if margin_error else margin,
        leverage=None if leverage_error else leverage,
        stop_loss=None if stop_error else stop,
        outside_universe=coin is None,
        unreadable=unreadable,
        reason="; ".join(reason_parts),
        unrealized_pnl=None if unrealized_error else unrealized,
    )


def _stop_from_position(row: dict) -> tuple[float | None, str | None]:
    numeric, error = _pick_agreeing(row, ("stopLossPrice", "stop_loss_price", "sl"), "position")
    if error:
        return None, error
    nested = row.get("stopLoss")
    nested_price: float | None = None
    if isinstance(nested, dict):
        nested_price, nested_error = _pick_agreeing(
            nested, ("price", "stopPrice", "triggerPrice", "stopLossPrice"), "stopLoss"
        )
        if nested_error:
            return None, nested_error
    elif nested is not None:
        nested_price = as_number(nested)
        if nested_price is None:
            return None, "stopLoss illisible"
    if numeric is not None and nested_price is not None and not _agree([numeric, nested_price], rel=0.001, abs_tol=0.0):
        return None, "stopLoss et stopLossPrice se contredisent"
    if numeric is not None:
        return numeric, None
    return nested_price, None


def parse_positions(payload: Any) -> PositionsRead:
    """Une liste vide (`[]`, forme réelle de list_futures_positions sans position) veut dire aucune position."""
    rows, error = _position_list(payload)
    if error or rows is None:
        return PositionsRead(False, error=error or "positions illisibles")
    positions = [_parse_one_position(row) for row in rows]
    if any(position.unreadable for position in positions):
        reasons = "; ".join(position.reason for position in positions if position.unreadable)
        return PositionsRead(
            False,
            positions=positions,
            error="au moins une position est illisible : aucun ordre ce passage. " + reasons,
        )
    margin_unknown = any(position.margin is None for position in positions)
    return PositionsRead(True, positions=positions, margin_unknown=margin_unknown)


def _order_list(payload: Any) -> tuple[list | None, str | None]:
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict):
        return None, "ordres TP/SL : la réponse n'est ni une liste ni un objet"
    for key in ("orders", "tpSlOrders", "items"):
        if key in payload:
            rows = payload.get(key)
            if not isinstance(rows, list):
                return None, f"clé {key} présente mais ce n'est pas une liste"
            return rows, None
    list_keys = [key for key, value in payload.items() if isinstance(value, list)]
    if len(list_keys) == 1:
        return payload[list_keys[0]], None
    if not list_keys:
        return None, "aucune liste d'ordres TP/SL. Clés : " + ", ".join(_keys(payload))
    return None, "plusieurs listes d'ordres TP/SL. Clés : " + ", ".join(list_keys)


_INACTIVE_ORDER_STATUSES = {
    "cancelled",
    "canceled",
    "filled",
    "fill",
    "executed",
    "triggered",
    "expired",
    "rejected",
    "closed",
}
_SL_KINDS = {
    "stop_loss",
    "stoploss",
    "sl",
    "stop",
    "stop_market",
    "stop_loss_market",
    "stop_loss_limit",
    "stop_limit",
}
_TP_KINDS = {
    "take_profit",
    "takeprofit",
    "tp",
    "take_profit_market",
    "take_profit_limit",
}


def _kind_tokens(value: Any) -> set[str]:
    if not isinstance(value, str) or not value.strip():
        return set()
    text = re.sub(r"([a-z])([A-Z])", r"\1_\2", value.strip())
    text = re.sub(r"[\s\-]+", "_", text).lower()
    compact = text.replace("_", "")
    return {text, compact}


def _order_role(row: dict) -> str | None:
    """« sl », « tp » ou None. Regarde `type` et `orderType` ensemble."""
    tokens: set[str] = set()
    for key in ("type", "orderType", "kind"):
        tokens |= _kind_tokens(row.get(key))
    is_sl = bool(tokens & _SL_KINDS) or any("stop" in token and "take" not in token for token in tokens)
    is_tp = bool(tokens & _TP_KINDS) or any(
        "take_profit" in token or token in {"tp", "takeprofit"} for token in tokens
    )
    if is_sl and is_tp:
        return "both"
    if is_sl:
        return "sl"
    if is_tp:
        return "tp"
    return None


def _order_status(row: dict) -> str:
    status = row.get("status")
    if not isinstance(status, str):
        return ""
    return re.sub(r"[\s\-]+", "_", status.strip().lower())


def parse_stop_orders(payload: Any) -> StopOrdersRead:
    """Lit les stops actifs. `triggerPrice` est le prix quand type/orderType dit stop.

    Les statuts cancelled et filled (et triggered, expired…) sont ignorés :
    ce ne sont plus des stops qui protègent la position.
    """
    rows, error = _order_list(payload)
    if error or rows is None:
        return StopOrdersRead(False, error=error or "ordres TP/SL illisibles")
    orders: list[StopOrder] = []
    for row in rows:
        if not isinstance(row, dict):
            return StopOrdersRead(False, error="un ordre TP/SL n'est pas un objet")
        if _order_status(row) in _INACTIVE_ORDER_STATUSES:
            continue
        pid = row.get("positionId", row.get("position_id"))
        if not isinstance(pid, str) or not pid.strip():
            return StopOrdersRead(False, error="ordre TP/SL sans positionId")
        role = _order_role(row)
        if role == "both":
            return StopOrdersRead(False, error="ordre à la fois stop et take-profit : rôle illisible")
        stop, stop_error = _pick_agreeing(row, ("stopLossPrice", "stop_loss_price", "sl"), "ordre")
        if stop_error:
            return StopOrdersRead(False, error=stop_error)
        if stop is None and role == "sl":
            stop, stop_error = _pick_agreeing(row, ("triggerPrice", "price", "stopPrice"), "ordre")
            if stop_error or stop is None:
                return StopOrdersRead(False, error=stop_error or "ordre stop sans triggerPrice")
        if role == "tp":
            continue
        if stop is None and role is None:
            has_tp = any(key in row for key in ("takeProfitPrice", "takeProfit", "tp"))
            if not has_tp:
                return StopOrdersRead(
                    False,
                    error="ordre TP/SL sans prix de stop ni type reconnaissable",
                )
        if stop is None:
            continue
        orders.append(StopOrder(position_id=pid.strip(), stop_loss=stop))
    return StopOrdersRead(True, orders=orders)


def _to_ms(value: Any) -> int | None:
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d+", text):
            value = int(text)
        else:
            iso = text.replace("Z", "+00:00")
            try:
                parsed = datetime.fromisoformat(iso)
            except ValueError:
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp() * 1000)
    number = as_number(value)
    if number is None:
        return None
    ts = int(number)
    if ts < 10**11:
        return ts * 1000
    if ts < 10**14:
        return ts
    if ts < 10**17:
        return ts // 1000
    return None


def _on_4h_boundary(open_ms: int) -> bool:
    return open_ms % FOUR_H_MS == 0


def _ohlc(row: dict) -> tuple[float, float, float, float] | None:
    long_names = ("open", "high", "low", "close")
    short_names = ("o", "h", "l", "c")
    if all(name in row for name in long_names):
        values = [as_number(row.get(name)) for name in long_names]
        if any(value is None for value in values):
            return None
        if all(name in row for name in short_names):
            shorts = [as_number(row.get(name)) for name in short_names]
            if any(value is None for value in shorts) or any(
                not _agree([left, right], rel=0.0, abs_tol=0.0) for left, right in zip(values, shorts)
            ):
                return None
        return values[0], values[1], values[2], values[3]  # type: ignore[return-value]
    if all(name in row for name in short_names):
        values = [as_number(row.get(name)) for name in short_names]
        if any(value is None for value in values):
            return None
        return values[0], values[1], values[2], values[3]  # type: ignore[return-value]
    return None


def _open_ms_from_dict(row: dict) -> int | None:
    for key in ("openTime", "open_time", "startTime", "start_time"):
        if key in row:
            return _to_ms(row.get(key))
    if "closeTime" in row or "close_time" in row:
        close_ms = _to_ms(row.get("closeTime", row.get("close_time")))
        if close_ms is None:
            return None
        if close_ms % FOUR_H_MS == 0:
            return close_ms - FOUR_H_MS
        if (close_ms + 1) % FOUR_H_MS == 0:
            return close_ms + 1 - FOUR_H_MS
        return None
    # get_candles MoonX : `time` est l'heure d'ouverture en millisecondes
    # (12:00, 16:00, 20:00 UTC…). `timestamp` et `t` restent ambigus.
    if "time" in row and "timestamp" not in row and "t" not in row:
        return _to_ms(row.get("time"))
    return None


def _candle_from_dict(row: dict) -> Candle | None:
    ohlc = _ohlc(row)
    open_ms = _open_ms_from_dict(row)
    if ohlc is None or open_ms is None:
        return None
    open_, high, low, close = ohlc
    if not _on_4h_boundary(open_ms):
        return None
    if high < low:
        return None
    if not (low - 1e-9 <= open_ <= high + 1e-9 and low - 1e-9 <= close <= high + 1e-9):
        return None
    return Candle(open_ms=open_ms, open=open_, high=high, low=low, close=close)


def _candle_from_list(row: list) -> Candle | None:
    """Format tableau accepté seulement si l'index 6 confirme que l'index 0 est l'ouverture."""
    if len(row) < 7:
        return None
    open_ms = _to_ms(row[0])
    close_ms = _to_ms(row[6])
    open_ = as_number(row[1])
    high = as_number(row[2])
    low = as_number(row[3])
    close = as_number(row[4])
    if None in (open_ms, close_ms, open_, high, low, close):
        return None
    assert open_ms is not None and close_ms is not None
    assert open_ is not None and high is not None and low is not None and close is not None
    delta = close_ms - open_ms
    if delta not in (FOUR_H_MS, FOUR_H_MS - 1):
        return None
    if not _on_4h_boundary(open_ms):
        return None
    if high < low or not (low <= open_ <= high and low <= close <= high):
        return None
    return Candle(open_ms=open_ms, open=open_, high=high, low=low, close=close)


def _candle_rows(payload: Any) -> tuple[list | None, str | None]:
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict):
        return None, "bougies : la réponse n'est ni une liste ni un objet"
    if "candles" in payload:
        rows = payload.get("candles")
        if not isinstance(rows, list):
            return None, "clé candles présente mais ce n'est pas une liste"
        return rows, None
    for key in ("data", "klines", "items"):
        if key in payload and isinstance(payload.get(key), list):
            # Une seule de ces clés, sinon ambigu.
            present = [name for name in ("data", "klines", "items") if isinstance(payload.get(name), list)]
            if len(present) > 1:
                return None, "plusieurs listes de bougies : " + ", ".join(present)
            return payload[key], None
    return None, "aucune liste de bougies (candles, data, klines, items). Clés : " + ", ".join(_keys(payload))


def parse_candles(payload: Any) -> ParseResult:
    rows, error = _candle_rows(payload)
    if error or rows is None:
        return ParseResult(False, error or "bougies illisibles")
    if not rows:
        return ParseResult(False, "liste de bougies vide")
    candles: list[Candle] = []
    for row in rows:
        if isinstance(row, dict):
            candle = _candle_from_dict(row)
        elif isinstance(row, list):
            candle = _candle_from_list(row)
        else:
            candle = None
        if candle is None:
            return ParseResult(
                False,
                "bougie illisible ou heure ambiguë (time = ouverture en ms, sur une frontière 4h ; "
                "timestamp seul refusé ; ou un tableau dont l'index 6 confirme l'ouverture). "
                f"Exemple de clés : {_keys(row) if isinstance(row, dict) else type(row).__name__}",
            )
        candles.append(candle)
    candles.sort(key=lambda candle: candle.open_ms)
    for previous, current in zip(candles, candles[1:]):
        if current.open_ms - previous.open_ms != FOUR_H_MS:
            return ParseResult(
                False,
                "les bougies 4h ne sont pas espacées de 4 heures exactement : série refusée",
            )
    return ParseResult(True, value=candles)


def parse_price(payload: Any) -> ParseResult:
    if isinstance(payload, (int, float, str)) and not isinstance(payload, bool):
        number = as_number(payload)
        if number is None or number <= 0:
            return ParseResult(False, "prix illisible")
        return ParseResult(True, value=number)
    if not isinstance(payload, dict):
        return ParseResult(False, "prix : la réponse n'est pas un objet")
    number, error = _pick_agreeing(payload, ("price", "last", "lastPrice", "markPrice"), "prix")
    if error:
        return ParseResult(False, error)
    if number is None or number <= 0:
        return ParseResult(False, "prix introuvable (price, last, lastPrice ou markPrice). Clés : " + ", ".join(_keys(payload)))
    return ParseResult(True, value=number)


def _trade_list(payload: Any) -> tuple[list | None, str | None]:
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict):
        return None, "historique : la réponse n'est ni une liste ni un objet"
    for key in ("trades", "history", "items"):
        if key in payload:
            rows = payload.get(key)
            if not isinstance(rows, list):
                return None, f"clé {key} présente mais ce n'est pas une liste"
            return rows, None
    list_keys = [key for key, value in payload.items() if isinstance(value, list)]
    if len(list_keys) == 1:
        return payload[list_keys[0]], None
    if not list_keys:
        return None, "aucune liste d'historique. Clés : " + ", ".join(_keys(payload))
    return None, "plusieurs listes d'historique. Clés : " + ", ".join(list_keys)


def parse_trade_history(payload: Any) -> ParseResult:
    rows, error = _trade_list(payload)
    if error or rows is None:
        return ParseResult(False, error or "historique illisible")
    trades: list[ClosedTrade] = []
    for row in rows:
        if not isinstance(row, dict):
            return ParseResult(False, "une ligne d'historique n'est pas un objet")
        pid_value = row.get("positionId", row.get("position_id"))
        pid = pid_value.strip() if isinstance(pid_value, str) and pid_value.strip() else None
        symbol_value = row.get("symbol", row.get("coin", row.get("pair")))
        coin = coin_from_symbol(symbol_value) if isinstance(symbol_value, str) else None
        side = _side(row.get("side"))
        exit_price, exit_error = _pick_agreeing(
            row, ("exitPrice", "exit_price", "closePrice", "close_price"), "historique"
        )
        if exit_error:
            return ParseResult(False, exit_error)
        pnl, pnl_error = _pick_agreeing(
            row, ("realizedPnl", "realisedPnl", "realized_pnl", "pnl"), "historique"
        )
        if pnl_error:
            return ParseResult(False, pnl_error)
        fees, fees_error = _pick_agreeing(row, ("fee", "fees", "commission"), "historique")
        if fees_error:
            fees = None
        status = row.get("status")
        status_text = status.strip() if isinstance(status, str) else None
        unreadable = pid is None or exit_price is None
        trades.append(
            ClosedTrade(
                position_id=pid,
                coin=coin,
                side=side,
                exit_price=exit_price,
                realized_pnl=pnl,
                status=status_text,
                unreadable=unreadable,
                fees=fees,
            )
        )
    return ParseResult(True, value=trades)


def round_price(price: float) -> float:
    """Arrondi d'envoi. Hypothèse à vérifier au premier passage réel (pas de tick size publié)."""
    if price >= 1000:
        decimals = 2
    elif price >= 1:
        decimals = 4
    elif price >= 0.01:
        decimals = 6
    else:
        decimals = 8
    return round(price, decimals)


def round_usdt(amount: float) -> float:
    quantized = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float(quantized)
