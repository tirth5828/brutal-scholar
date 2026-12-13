"""mcp serve|config. WORKSTREAM K2 owns this file.

    mcp serve        a thin, opt-in MCP server on stdio exposing search, get entry and add paper
    mcp config       the snippet to add to Claude Desktop's config by hand; writes nothing

Off unless the user registers it. No new dependencies: the protocol is plain JSON-RPC on stdio.

`mcp serve` is the one long-running command. While it serves, stdout belongs to the protocol
(see `brutal_scholar.mcpserver`), so it never returns a result for the usual envelope: when the
client closes stdin it ends the process with exit code 0 (SystemExit, which the command's
`except Exception` lets through), and nothing more is written to stdout.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("mcp", parents=[common], help="the opt-in MCP server")
    s = actions(p)
    s.add_parser("serve", parents=[common], help="serve search, get entry and add paper on stdio")
    s.add_parser("config", parents=[common], help="the Claude Desktop config snippet; writes nothing")


def run(args, ctx):
    from .. import mcpserver
    if args.action == "config":
        data = mcpserver.config_snippet()
        if not data["command_found"]:
            ctx.warn("The brutal-scholar command is not on PATH, so the snippet names it without a folder. Run "
                     "/brutal-scholar:setup to install it, then run `brutal-scholar mcp config` again for its full "
                     "path.")
        return data
    mcpserver.serve_stdio(getattr(args, "data_dir", None))
    raise SystemExit(0)
