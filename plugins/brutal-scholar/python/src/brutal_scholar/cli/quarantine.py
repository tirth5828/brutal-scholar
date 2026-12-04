"""quarantine. WORKSTREAM G owns this file. Phase 0 stub."""


def register(sub, common):
    sub.add_parser("quarantine", parents=[common], help="files ingest was unsure about: list | answer")


def run(args, ctx):
    from ..errors import NotImplementedYet
    raise NotImplementedYet("`brutal-scholar quarantine` is not built yet.", "Workstream G.")
