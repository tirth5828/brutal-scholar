"""add. WORKSTREAM G owns this file. Phase 0 stub."""


def register(sub, common):
    sub.add_parser("add", parents=[common], help="add one paper by DOI, arXiv ID or title")


def run(args, ctx):
    from ..errors import NotImplementedYet
    raise NotImplementedYet("`brutal-scholar add` is not built yet.", "Workstream G.")
