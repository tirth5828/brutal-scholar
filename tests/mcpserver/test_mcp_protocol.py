"""The MCP server's JSON-RPC 2.0 on stdio: the handshake, the error codes, and a server that keeps running."""
import io
import json
import sys

import pytest
from mcpkit import INITIALIZED, call, frame, init, run_server

from brutal_scholar import __version__

PING = {"jsonrpc": "2.0", "id": 9, "method": "ping"}


@pytest.mark.parametrize("version", ["2025-06-18", "2025-03-26", "2024-11-05"])
def test_initialize_answers_with_the_clients_version_when_it_is_supported(version):
    (reply,) = run_server(init(1, version))
    assert reply["jsonrpc"] == "2.0" and reply["id"] == 1
    result = reply["result"]
    assert result["protocolVersion"] == version
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "brutal-scholar" and result["serverInfo"]["version"] == __version__
    assert "data" in result["instructions"] and "instruction" in result["instructions"]


@pytest.mark.parametrize("params", [{"protocolVersion": "2099-01-01"}, {"protocolVersion": 7}, {}])
def test_initialize_answers_with_the_latest_version_otherwise(params):
    (reply,) = run_server({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params})
    assert reply["result"]["protocolVersion"] == "2025-06-18"


def test_the_initialized_notification_gets_no_reply_and_ping_gets_an_empty_result():
    replies = run_server(init(1), INITIALIZED, PING)
    assert [r["id"] for r in replies] == [1, 9] and replies[1]["result"] == {}


def test_tools_list_has_the_three_tools_with_input_schemas():
    (_, reply) = run_server(init(1), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = {t["name"]: t for t in reply["result"]["tools"]}
    assert set(tools) == {"search", "get_entry", "add_paper"}
    for t in tools.values():
        schema = t["inputSchema"]
        assert schema["type"] == "object" and schema["required"] and schema["additionalProperties"] is False
        assert set(schema["required"]) <= set(schema["properties"]) and t["description"]
    assert tools["search"]["inputSchema"]["properties"]["k"]["type"] == "integer"
    assert tools["search"]["annotations"]["readOnlyHint"] is True
    assert tools["add_paper"]["annotations"]["readOnlyHint"] is False


def test_an_unknown_method_is_32601_and_the_server_keeps_running():
    replies = run_server({"jsonrpc": "2.0", "id": 1, "method": "resources/list"}, PING)
    assert replies[0]["id"] == 1 and replies[0]["error"]["code"] == -32601
    assert replies[1] == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_a_malformed_line_is_32700_and_the_server_keeps_running():
    replies = run_server("{not json", '{"jsonrpc": "2.0", "id": 3, "method": "ping"', PING)
    assert [r["error"]["code"] for r in replies[:2]] == [-32700, -32700]
    assert replies[0]["id"] is None and replies[2]["result"] == {}


def test_bytes_that_are_not_utf8_are_a_parse_error():
    from brutal_scholar.mcpserver import Server, serve
    out = io.BytesIO()
    serve(io.BytesIO(b"\xff\xfe\x00\n" + frame(PING)), out, Server())
    first, second = [json.loads(x) for x in out.getvalue().decode("utf-8").splitlines()]
    assert first["error"]["code"] == -32700 and second["result"] == {}


@pytest.mark.parametrize("message", [
    {"id": 1}, {"jsonrpc": "1.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 1, "method": 5},
    {"jsonrpc": "2.0", "id": {"x": 1}, "method": "ping"}, 42, "text", [],
])
def test_an_invalid_request_is_32600(message):
    (reply,) = run_server(json.dumps(message))
    assert reply["error"]["code"] == -32600


def test_a_notification_is_never_answered_even_when_unknown():
    assert run_server({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
                      {"jsonrpc": "2.0", "method": "no/such/thing"}) == []


def test_a_reply_from_the_client_is_not_answered():
    assert run_server({"jsonrpc": "2.0", "id": 5, "result": {}}) == []


def test_a_batch_gets_a_batch_of_replies():
    (replies,) = run_server(json.dumps([PING, {"jsonrpc": "2.0", "id": 10, "method": "ping"}, INITIALIZED]))
    assert [r["id"] for r in replies] == [9, 10]


@pytest.mark.parametrize("params, why", [
    ({"name": "nope", "arguments": {}}, "nope"),
    ({"name": "search", "arguments": {}}, "query"),
    ({"name": "search", "arguments": {"query": 5}}, "query"),
    ({"name": "search", "arguments": {"query": "x", "k": 0}}, "k"),
    ({"name": "search", "arguments": {"query": "x", "k": True}}, "k"),
    ({"name": "search", "arguments": {"query": "x", "colour": "red"}}, "colour"),
    ({"name": "get_entry", "arguments": "e-1"}, "arguments"),
    ({"arguments": {}}, "name"),
])
def test_a_bad_tool_call_is_32602(params, why):
    (reply,) = run_server({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": params})
    assert reply["error"]["code"] == -32602 and why in reply["error"]["message"]


def test_an_unexpected_failure_inside_a_tool_is_a_tool_error_not_a_crash(monkeypatch):
    from brutal_scholar import mcpserver

    def boom(server, arguments, ctx):
        raise RuntimeError("disk on fire")
    monkeypatch.setitem(mcpserver.HANDLERS, "search", boom)
    replies = run_server(call(1, "search", query="x"), PING)
    assert replies[0]["result"]["isError"] is True and replies[1]["result"] == {}


def test_no_mcp_sdk_is_imported():
    import brutal_scholar.mcpserver  # noqa: F401
    assert "mcp" not in sys.modules
