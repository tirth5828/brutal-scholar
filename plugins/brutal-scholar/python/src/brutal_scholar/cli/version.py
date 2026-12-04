from .. import __version__


def register(sub, common):
    sub.add_parser("version", parents=[common], help="print the version")


def run(args, ctx):
    return {"version": __version__}
