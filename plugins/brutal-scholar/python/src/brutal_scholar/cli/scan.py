"""scan. WORKSTREAM B owns this file. Phase 0 stub."""


def register(sub, common):
    sub.add_parser("scan", parents=[common], help="look at folders without adding anything (--census)")


def run(args, ctx):
    from ..errors import NotImplementedYet
    raise NotImplementedYet("`brutal-scholar scan` is not built yet.", "Workstream B.")
