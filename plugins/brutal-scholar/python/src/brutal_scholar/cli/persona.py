"""persona list | show | panel | set-model | cap | add. WORKSTREAM C owns this file."""
from ._stub import actions, pending

MODELS = ("opus", "sonnet", "haiku", "inherit")


def register(sub, common):
    p = sub.add_parser("persona", parents=[common], help="the reviewer and idea personas")
    s = actions(p)
    ls = s.add_parser("list", parents=[common], help="the effective roster")
    ls.add_argument("--panel", choices=("review", "ideas"))
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("name")
    pa = s.add_parser("panel", parents=[common], help="who sits on a panel, after the cap")
    pa.add_argument("--panel", choices=("review", "ideas"), required=True)
    pa.add_argument("--skip", action="append", default=[], help="a persona whose lens has nothing to check")
    sm = s.add_parser("set-model", parents=[common])
    sm.add_argument("name")
    sm.add_argument("model", choices=MODELS)
    cp = s.add_parser("cap", parents=[common], help="the most voting personas per panel")
    cp.add_argument("value", help="a number, or none")
    ad = s.add_parser("add", parents=[common], help="a custom persona, from Markdown on standard input")
    ad.add_argument("name")
    ad.add_argument("--from", dest="source", default="-")


def run(args, ctx):
    pending("persona", args.action)
