"""project new | list | show | set | link. WORKSTREAM F owns this file."""
from ._stub import actions, pending

STAGES = ("idea", "planning", "experiments", "writing", "submitted", "revision", "camera-ready", "done", "paused")


def register(sub, common):
    p = sub.add_parser("project", parents=[common], help="project records")
    s = actions(p)
    n = s.add_parser("new", parents=[common])
    n.add_argument("slug")
    n.add_argument("--title", required=True)
    n.add_argument("--venue", action="append", default=[], help="KEY:YEAR, repeatable")
    n.add_argument("--deadline", help="YYYY-MM-DD")
    n.add_argument("--team")
    n.add_argument("--folder", action="append", default=[])
    n.add_argument("--stage", choices=STAGES, default="planning")
    s.add_parser("list", parents=[common])
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("slug")
    se = s.add_parser("set", parents=[common])
    se.add_argument("slug")
    se.add_argument("--stage", choices=STAGES)
    se.add_argument("--deadline")
    se.add_argument("--pin", help="a number, or none")
    for flag in ("--wait", "--unwait", "--block", "--unblock"):
        se.add_argument(flag, action="append", default=[])
    lk = s.add_parser("link", parents=[common])
    lk.add_argument("slug")
    g = lk.add_mutually_exclusive_group(required=True)
    g.add_argument("--entry")
    g.add_argument("--idea")
    g.add_argument("--draft")
    g.add_argument("--folder")


def run(args, ctx):
    pending("project", args.action)
