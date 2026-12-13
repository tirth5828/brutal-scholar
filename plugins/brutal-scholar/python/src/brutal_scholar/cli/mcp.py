"""mcp serve|config. WORKSTREAM K2 owns this file.

    mcp serve        a thin, opt-in MCP server on stdio exposing search, get entry and add paper
    mcp config       the snippet to add to Claude Desktop's config by hand; writes nothing

Off unless the user registers it. No new dependencies: the protocol is plain JSON-RPC on stdio.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("mcp", parents=[common], help="the opt-in MCP server")
    s = actions(p)
    s.add_parser("serve", parents=[common], help="serve search, get entry and add paper on stdio")
    s.add_parser("config", parents=[common], help="the Claude Desktop config snippet; writes nothing")


def run(args, ctx):
    pending("mcp", args.action)
