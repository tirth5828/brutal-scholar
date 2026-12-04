"""doctor. WORKSTREAM F owns this file. Phase 0 stub."""


def register(sub, common):
    sub.add_parser("doctor", parents=[common], help="check that everything brutal-scholar needs is in place")


def run(args, ctx):
    from ..errors import NotImplementedYet
    raise NotImplementedYet("`brutal-scholar doctor` is not built yet.", "Workstream F.")
