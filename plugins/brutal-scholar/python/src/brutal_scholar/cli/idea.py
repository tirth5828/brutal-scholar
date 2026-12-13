"""idea capture | inbox | intake | list | show | set | stage | next | similar | vocab | queue | morning.
WORKSTREAM E owns this file. Ideas never leave the machine (ADR 0003).
"""
from ._stub import actions, pending

STATES = ("seed", "researched", "forged", "promoted", "parked", "dropped")
STAGES = ("intake", "prior-work", "tournament", "forge", "lit-review", "brief")


def register(sub, common):
    p = sub.add_parser("idea", parents=[common], help="the idea bank")
    s = actions(p)
    c = s.add_parser("capture", parents=[common], help="save a seed into the inbox")
    c.add_argument("text", nargs="?", help="the seed, or - for standard input")
    c.add_argument("--via", choices=("chat", "shortcut", "email", "remote"), default="chat")
    s.add_parser("inbox", parents=[common], help="seeds waiting, in capture order")
    it = s.add_parser("intake", parents=[common], help="turn an inbox seed into an idea")
    it.add_argument("file", nargs="?", help="the inbox file")
    it.add_argument("--text", help="the seed itself, or - for standard input")
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--state", choices=STATES)
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("id")
    se = s.add_parser("set", parents=[common])
    se.add_argument("id")
    se.add_argument("--state", choices=STATES)
    se.add_argument("--revisit", help="YYYY-MM-DD, when parking")
    se.add_argument("--reason", help="why, when dropping")
    se.add_argument("--project", help="link a project")
    se.add_argument("--mode", choices=("full", "quick"))
    sg = s.add_parser("stage", parents=[common], help="checkpoint a stage")
    sg.add_argument("id")
    sg.add_argument("stage", choices=STAGES)
    sg.add_argument("--done", action="store_true", required=True)
    nx = s.add_parser("next", parents=[common], help="the next stage to run")
    nx.add_argument("id")
    si = s.add_parser("similar", parents=[common], help="old ideas close to this one, dropped ones included")
    si.add_argument("id", help="an idea id, or - for text on standard input")
    si.add_argument("-k", type=int, default=5)
    vo = s.add_parser("vocab", parents=[common], help="technical terms from your own papers and references")
    vo.add_argument("-n", type=int, default=300)
    s.add_parser("queue", parents=[common], help="seeds waiting, and today's runs against the budget")
    mo = s.add_parser("morning", parents=[common], help="the facts for the morning brief")
    mo.add_argument("--date", help="YYYY-MM-DD (default today)")


def run(args, ctx):
    pending("idea", args.action)
