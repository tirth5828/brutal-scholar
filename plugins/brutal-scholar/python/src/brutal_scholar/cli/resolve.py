"""resolve. WORKSTREAM C owns this file. Phase 0 stub."""


def register(sub, common):
    sub.add_parser("resolve", parents=[common], help="look up metadata for entries that are still pending")


def run(args, ctx):
    from ..errors import NotImplementedYet
    raise NotImplementedYet("`brutal-scholar resolve` is not built yet.", "Workstream C.")
