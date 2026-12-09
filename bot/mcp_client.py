"""Client JSON-RPC pour le MCP MoonX (HTTP streamable, JSON ou SSE).

Le jeton reste dans l'URL. Il n'est jamais écrit dans les journaux.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

import httpx

from bot.parsing import as_number
from bot.redact import redact

WRITE_TOOLS = frozenset(
    {
        "open_futures_position",
        "close_futures_position",
        "set_futures_tp_sl",
        "close_all_futures_positions",
        "clear_futures_tp_sl",
    }
)
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class MoonXError(Exception):
    pass


class DryRunBlocked(MoonXError):
    """Un ordre a été bloqué parce que le bot est en simulation."""


class ToolError(MoonXError):
    """L'outil a répondu une erreur métier, ou une enveloppe illisible."""


def guard_write(name: str, arguments: dict) -> None:
    """Dernière barrière avant l'envoi. Refuse tout ordre sans stop valide."""
    if name in {"close_all_futures_positions", "clear_futures_tp_sl"}:
        raise MoonXError(f"{name} est interdit : le bot ne ferme pas tout le compte et n'enlève pas les stops")
    if name == "open_futures_position":
        _guard_open(arguments)
        return
    if name == "set_futures_tp_sl":
        _guard_set_sl(arguments)
        return
    if name == "close_futures_position":
        _guard_close(arguments)
        return
    raise MoonXError(f"outil d'écriture non prévu : {name}")


def _guard_open(args: dict) -> None:
    if args.get("side") not in {"long", "short"}:
        raise MoonXError("ouverture refusée : sens invalide")
    margin = as_number(args.get("marginUsdt"))
    if margin is None or margin <= 0:
        raise MoonXError("ouverture refusée : marge invalide")
    leverage = args.get("leverage")
    if isinstance(leverage, bool) or not isinstance(leverage, (int, float)) or int(leverage) != leverage:
        raise MoonXError("ouverture refusée : levier invalide")
    if not 1 <= int(leverage) <= 20:
        raise MoonXError("ouverture refusée : levier hors de 1x–20x")
    if args.get("mode") != "futures":
        raise MoonXError("ouverture refusée : le mode doit être futures")
    if args.get("marginMode") != "isolated":
        raise MoonXError("ouverture refusée : la marge doit être isolated")
    stop = as_number(args.get("stopLossPrice"))
    if stop is None or stop <= 0:
        raise MoonXError("ouverture refusée : stopLossPrice manquant ou invalide. Ordre non envoyé.")
    if any(key in args for key in ("takeProfitPrice", "takeProfit", "takeProfitGainPercent")):
        raise MoonXError("ouverture refusée : take-profit interdit par la stratégie")
    symbol = args.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise MoonXError("ouverture refusée : symbole manquant")


def _guard_set_sl(args: dict) -> None:
    """Stop seul, ou stop inchangé accompagné d'un take-profit partiel de 50 %."""
    if not isinstance(args.get("positionId"), str) or not args["positionId"].strip():
        raise MoonXError("stop refusé : positionId manquant")
    if any(key in args for key in ("takeProfitGainPercent", "takeProfit", "stopLossLossPercent")):
        raise MoonXError("stop refusé : pas de take-profit en pourcentage")
    has_tp = "takeProfitPrice" in args
    stop = as_number(args.get("stopLossPrice"))
    if not has_tp:
        if stop is None or stop <= 0:
            raise MoonXError("stop refusé : stopLossPrice manquant ou invalide. Ordre non envoyé.")
        return
    if stop is None or stop <= 0:
        raise MoonXError(
            "take-profit refusé : le stop actuel doit être renvoyé tel quel pour ne pas l'effacer"
        )
    tp = as_number(args.get("takeProfitPrice"))
    if tp is None or tp <= 0:
        raise MoonXError("take-profit refusé : prix invalide")
    fraction = as_number(args.get("takeProfitCloseFraction"))
    if fraction != 50:
        raise MoonXError("take-profit refusé : seule la clôture partielle de 50 % est autorisée")


def _guard_close(args: dict) -> None:
    if not isinstance(args.get("positionId"), str) or not args["positionId"].strip():
        raise MoonXError("clôture refusée : positionId manquant")
    percentage = args.get("percentage", 100)
    if as_number(percentage) != 100:
        raise MoonXError("clôture refusée : seule la clôture totale (100 %) est autorisée")


def unwrap_tool_result(result: Any) -> Any:
    """Sort le JSON utile d'une réponse tools/call. Refuse les enveloppes ambiguës."""
    if not isinstance(result, dict):
        raise ToolError("résultat MCP illisible (pas un objet)")
    if result.get("isError") is True:
        raise ToolError(redact(_joined_text(result) or "erreur outil MoonX"))
    structured = result.get("structuredContent")
    if isinstance(structured, (dict, list)):
        return structured
    if "structuredContent" in result and result.get("structuredContent") is not None:
        raise ToolError("structuredContent illisible")
    content = result.get("content")
    if not isinstance(content, list):
        raise ToolError("enveloppe MCP sans content ni structuredContent")
    texts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            raise ToolError("bloc MCP illisible")
        if block.get("type") != "text" or not isinstance(block.get("text"), str):
            raise ToolError("bloc MCP non texte : forme inattendue")
        texts.append(block["text"])
    if len(texts) != 1:
        raise ToolError(f"réponse MCP : {len(texts)} blocs texte, forme ambiguë")
    try:
        return json.loads(texts[0])
    except json.JSONDecodeError as exc:
        raise ToolError("le texte MCP n'est pas du JSON") from exc


def parse_rpc_body(content_type: str, body: str, rpc_id: int) -> Any:
    """Lit une réponse HTTP JSON ou SSE et renvoie le champ result."""
    stripped = body.lstrip()
    ctype = (content_type or "").lower()
    if "text/event-stream" in ctype or stripped.startswith("event:") or stripped.startswith("data:"):
        message = _message_from_sse(body, rpc_id)
        return _result_from_message(message, rpc_id)
    try:
        message = json.loads(body)
    except json.JSONDecodeError as exc:
        raise MoonXError("réponse MoonX ni JSON ni SSE") from exc
    return _result_from_message(message, rpc_id)


def _message_from_sse(body: str, rpc_id: int) -> dict:
    data_lines: list[str] = []
    messages: list[Any] = []

    def flush() -> None:
        if not data_lines:
            return
        raw = "\n".join(data_lines).strip()
        data_lines.clear()
        if not raw or raw == "[DONE]":
            return
        try:
            messages.append(json.loads(raw))
        except json.JSONDecodeError:
            return

    for line in body.splitlines():
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
            continue
        if line.strip() == "":
            flush()
    flush()
    for message in messages:
        if isinstance(message, dict) and message.get("id") in (rpc_id, str(rpc_id)):
            return message
    for message in messages:
        if isinstance(message, dict) and "error" in message and "id" not in message:
            return message
    raise MoonXError("flux SSE sans réponse JSON-RPC pour cet appel")


def _result_from_message(message: Any, rpc_id: int) -> Any:
    if not isinstance(message, dict):
        raise MoonXError("message JSON-RPC illisible")
    if "error" in message and message["error"]:
        err = message["error"]
        text = err.get("message") if isinstance(err, dict) else str(err)
        raise MoonXError(redact(str(text or "erreur JSON-RPC")))
    if message.get("id") not in (rpc_id, str(rpc_id)):
        raise MoonXError("identifiant JSON-RPC inattendu")
    if "result" not in message:
        raise MoonXError("réponse JSON-RPC sans result")
    return message["result"]


def _joined_text(result: dict) -> str:
    content = result.get("content")
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return redact(" ".join(parts))


class MoonXClient:
    """Une session MCP par exécution du bot."""

    def __init__(
        self,
        url: str,
        dry_run: bool,
        sleeper: Callable[[float], None] | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        if not url or "token=" not in url:
            raise MoonXError("URL MCP absente ou sans jeton. Aucun ordre envoyé.")
        if not url.startswith("https://"):
            raise MoonXError("URL MCP refusée : seul https est accepté. Aucun ordre envoyé.")
        self._url = url
        self.dry_run = dry_run
        self._sleep = sleeper or time.sleep
        self._http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))
        self._owns_http = http is None
        self._session_id: str | None = None
        self._rpc_id = 0
        self._ready = False

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "MoonXClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def call_tool(self, name: str, arguments: dict | None = None) -> Any:
        self._ensure_ready()
        payload_args = dict(arguments or {})
        if name in WRITE_TOOLS:
            if self.dry_run:
                raise DryRunBlocked(f"simulation : {name} n'est pas envoyé")
            guard_write(name, payload_args)
        rpc_id = self._next_id()
        message = {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": payload_args},
        }
        result = self._rpc(message, rpc_id)
        return unwrap_tool_result(result)

    def list_tools(self) -> Any:
        self._ensure_ready()
        rpc_id = self._next_id()
        message = {"jsonrpc": "2.0", "id": rpc_id, "method": "tools/list", "params": {}}
        return self._rpc(message, rpc_id)

    def _ensure_ready(self) -> None:
        if self._ready:
            return
        rpc_id = self._next_id()
        self._rpc(
            {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "enzo-trend", "version": "1.0.0"},
                },
            },
            rpc_id,
        )
        # Notification : pas d'identifiant, pas de corps utile.
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_body=False)
        self._ready = True

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _rpc(self, message: dict, rpc_id: int) -> Any:
        response = self._post(message, expect_body=True)
        content_type = response.headers.get("content-type", "")
        try:
            return parse_rpc_body(content_type, response.text, rpc_id)
        except MoonXError:
            raise
        except Exception as exc:  # forme vraiment inattendue
            raise MoonXError("réponse MoonX illisible") from exc

    def _post(self, message: dict, expect_body: bool) -> httpx.Response:
        last_error = "réseau indisponible"
        for attempt in range(4):
            try:
                response = self._http.post(self._url, json=message, headers=self._headers())
            except httpx.TransportError:
                last_error = "erreur réseau vers MoonX"
                self._backoff(attempt)
                continue
            session = response.headers.get("mcp-session-id")
            if session:
                self._session_id = session
            if response.status_code in _RETRY_STATUS:
                last_error = f"HTTP {response.status_code}"
                self._backoff(attempt)
                continue
            if response.status_code >= 400:
                body = redact(response.text[:400])
                raise MoonXError(f"HTTP {response.status_code} : {body}")
            if not expect_body or response.status_code == 202 or not response.content:
                return response
            return response
        raise MoonXError(f"{last_error} après 4 essais. Aucun ordre supplémentaire.")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2024-11-05",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _backoff(self, attempt: int) -> None:
        if attempt >= 3:
            return
        self._sleep(float(2**attempt))
