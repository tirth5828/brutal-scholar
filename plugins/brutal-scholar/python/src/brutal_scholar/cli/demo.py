"""demo install. WORKSTREAM G owns this file."""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("demo", parents=[common], help="the demo data folder")
    s = actions(p)
    i = s.add_parser("install", parents=[common], help="build the demo data folder")
    i.add_argument("dir", help="where to put it")
    i.add_argument("--no-fetch", action="store_true", help="records only; fetch the papers later")


def run(args, ctx):
    pending("demo", args.action)
