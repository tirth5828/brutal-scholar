"""models. WORKSTREAM E owns this file. Phase 0 stub."""


def register(sub, common):
    sub.add_parser("models", parents=[common], help="the embedding model: pull | status")


def run(args, ctx):
    from ..errors import NotImplementedYet
    raise NotImplementedYet("`brutal-scholar models` is not built yet.", "Workstream E.")
