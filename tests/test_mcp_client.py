import pytest

from bot.mcp_client import DryRunBlocked, MoonXClient, MoonXError, guard_write, parse_rpc_body, unwrap_tool_result
from bot.redact import redact


def test_enveloppe_json_et_sse():
    body = '{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{\\"price\\": 10}"}]}}'
    result = parse_rpc_body("application/json", body, 2)
    assert unwrap_tool_result(result) == {"price": 10}

    sse = "\n".join(
        [
            "event: message",
            'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}',
            "",
            "data: {\"jsonrpc\":\"2.0\",\"id\":7,\"result\":{\"structuredContent\":{\"positions\":[]}}}",
            "",
        ]
    )
    result = parse_rpc_body("text/event-stream", sse, 7)
    assert unwrap_tool_result(result) == {"positions": []}


def test_plusieurs_blocs_texte_refuses():
    with pytest.raises(Exception):
        unwrap_tool_result(
            {"content": [{"type": "text", "text": "{}"}, {"type": "text", "text": "{}"}]}
        )


def test_ouverture_sans_stop_refusee():
    with pytest.raises(MoonXError):
        guard_write(
            "open_futures_position",
            {
                "symbol": "ETH",
                "side": "long",
                "marginUsdt": 2,
                "leverage": 5,
                "mode": "futures",
                "marginMode": "isolated",
            },
        )


def test_ouverture_valide_passe_la_barriere():
    guard_write(
        "open_futures_position",
        {
            "symbol": "ETH",
            "side": "long",
            "marginUsdt": 2,
            "leverage": 5,
            "mode": "futures",
            "marginMode": "isolated",
            "stopLossPrice": 90.5,
        },
    )


def test_client_sec_bloque_avant_le_reseau(monkeypatch):
    client = MoonXClient("https://api.moon-x.io/mcp?token=mcp_secret", dry_run=True)
    client._ready = True

    def boom(*_args, **_kwargs):
        raise AssertionError("le réseau ne doit pas être contacté")

    monkeypatch.setattr(client, "_post", boom)
    with pytest.raises(DryRunBlocked):
        client.call_tool(
            "open_futures_position",
            {
                "symbol": "ETH",
                "side": "long",
                "marginUsdt": 2,
                "leverage": 5,
                "mode": "futures",
                "marginMode": "isolated",
                "stopLossPrice": 10,
            },
        )


def test_jeton_masque():
    secret = "https://api.moon-x.io/mcp?token=mcp_super_secret"
    assert "super_secret" not in redact(f"échec sur {secret}")
    assert "token=***" in redact("voir token=mcp_super_secret&x=1")
