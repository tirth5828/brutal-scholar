"""tournament new | pair | record | standings. WORKSTREAM C owns this file.

A Swiss tournament with Elo ratings over idea candidates; the judging is done by
the persona panel, this only keeps the schedule and the arithmetic.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("tournament", parents=[common], help="Swiss pairing and Elo for idea candidates")
    s = actions(p)
    n = s.add_parser("new", parents=[common])
    n.add_argument("dir", help="the folder that holds tournament.json (an idea's folder)")
    n.add_argument("--candidates", required=True, help="a JSON file of [{id, title}], or -")
    for name in ("pair", "standings"):
        x = s.add_parser(name, parents=[common])
        x.add_argument("dir")
    r = s.add_parser("record", parents=[common], help="results of one round, as JSON")
    r.add_argument("dir")
    r.add_argument("--from", dest="source", default="-")


def run(args, ctx):
    pending("tournament", args.action)
