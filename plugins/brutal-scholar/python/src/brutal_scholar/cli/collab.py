"""collab team | person | sent | log-send. WORKSTREAM I owns this file.

Mail and calendars are read through the researcher's Claude connectors, never
here. This keeps teams, people and the log of what was sent after a yes.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("collab", parents=[common], help="teams, collaborators and the send log")
    s = actions(p)
    t = s.add_parser("team", parents=[common])
    ts = t.add_subparsers(dest="team_action", required=True, parser_class=type(t))
    ta = ts.add_parser("add", parents=[common])
    ta.add_argument("id")
    ta.add_argument("--name", required=True)
    ta.add_argument("--project", action="append", default=[])
    ts.add_parser("list", parents=[common])
    tsh = ts.add_parser("show", parents=[common])
    tsh.add_argument("id")
    pe = s.add_parser("person", parents=[common])
    ps = pe.add_subparsers(dest="person_action", required=True, parser_class=type(pe))
    pa = ps.add_parser("add", parents=[common])
    pa.add_argument("email")
    pa.add_argument("--name", required=True)
    pa.add_argument("--team", action="append", default=[])
    ps.add_parser("list", parents=[common])
    se = s.add_parser("sent", parents=[common], help="what was sent, newest first")
    se.add_argument("--limit", type=int, default=50)
    lg = s.add_parser("log-send", parents=[common], help="record one send (used only by confirm-and-send)")
    lg.add_argument("--from", dest="source", default="-")


def run(args, ctx):
    pending("collab", args.action)
