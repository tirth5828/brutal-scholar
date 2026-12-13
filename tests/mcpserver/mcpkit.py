"""Helpers for the MCP server tests (workstream K2). Imported by name: `from mcpkit import ...`.

The server is driven through in-memory streams: lines in, lines out, exactly as on stdio.
"""
import io
import json


def frame(*messages) -> bytes:
    """Newline-delimited JSON-RPC, as a client writes it. A str is sent as it is (a malformed line)."""
    lines = []
    for m in messages:
        lines.append(m if isinstance(m, str) else json.dumps(m))
    return ("\n".join(lines) + "\n").encode("utf-8")


def run_server(*messages, data_dir=None):
    """Serve the messages through in-memory streams; return every reply line, parsed."""
    from brutal_scholar.mcpserver import Server, serve
    out = io.BytesIO()
    serve(io.BytesIO(frame(*messages)), out, Server(data_dir=str(data_dir) if data_dir else None))
    raw = out.getvalue().decode("utf-8")
    assert raw == "" or raw.endswith("\n")
    return [json.loads(line) for line in raw.splitlines()]


def init(id=0, version="2025-06-18"):
    return {"jsonrpc": "2.0", "id": id, "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": {},
                       "clientInfo": {"name": "test-client", "version": "1"}}}


INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def call(rid, name, /, **arguments):
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


def payload(reply):
    """The JSON a tool result carries in its last text block."""
    blocks = reply["result"]["content"]
    assert all(b["type"] == "text" for b in blocks)
    return json.loads(blocks[-1]["text"])
