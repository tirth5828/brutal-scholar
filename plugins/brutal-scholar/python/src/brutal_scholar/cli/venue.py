"""venue refresh | find | show | accepted | brief | filter | watch. WORKSTREAM B owns this file.

Venue facts from ccfddl (deadlines, ranks, sourced acceptance rates) and dblp
SPARQL (accepted papers). Policies and formats come from the venue's own pages,
read by the venue-intel skill.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("venue", parents=[common], help="venue data, briefs and the deadline watch list")
    s = actions(p)
    r = s.add_parser("refresh", parents=[common], help="fetch ccfddl's venue data (cached for 7 days)")
    r.add_argument("--force", action="store_true")
    fi = s.add_parser("find", parents=[common], help="venues whose name matches")
    fi.add_argument("text")
    sh = s.add_parser("show", parents=[common], help="dates, ranks and acceptance history of one venue")
    sh.add_argument("key")
    sh.add_argument("--year", type=int)
    ac = s.add_parser("accepted", parents=[common], help="accepted papers of one edition, from dblp")
    ac.add_argument("key")
    ac.add_argument("--year", type=int, required=True)
    ac.add_argument("-k", type=int, default=30)
    ac.add_argument("--as-leads", action="store_true", help="add them to the library as venue-tagged leads")
    b = s.add_parser("brief", parents=[common], help="where the venue brief lives, and whether it is stale")
    b.add_argument("key")
    b.add_argument("--year", type=int, required=True)
    b.add_argument("--track", default="")
    fl = s.add_parser("filter", parents=[common], help="venues that pass the hard constraints")
    fl.add_argument("--within-days", type=int)
    fl.add_argument("--rank-floor", choices=("A*", "A", "B", "C"))
    fl.add_argument("--ccf-floor", choices=("A", "B", "C"))
    fl.add_argument("--virtual", action="store_true", help="only venues with a virtual option known")
    fl.add_argument("--field", help="ccfddl's field code, such as AI, DB or CG")
    w = s.add_parser("watch", parents=[common], help="the deadline watch list")
    ws = w.add_subparsers(dest="watch_action", required=True, parser_class=type(w))
    wa = ws.add_parser("add", parents=[common])
    wa.add_argument("key")
    wa.add_argument("--year", type=int, required=True)
    ws.add_parser("list", parents=[common])
    wc = ws.add_parser("check", parents=[common], help="extensions and approaching dates")
    wc.add_argument("--days", type=int, default=30)
    wset = ws.add_parser("set", parents=[common], help="record a date read from the venue's page")
    wset.add_argument("key")
    wset.add_argument("--year", type=int, required=True)
    wset.add_argument("--date", action="append", required=True, help="NAME=YYYY-MM-DD, e.g. camera_ready=2027-05-01")
    wset.add_argument("--source", required=True, help="the page that states the date")


def run(args, ctx):
    pending("venue", args.action)
