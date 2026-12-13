"""experiment add | list | show | set | schedule | ics. WORKSTREAM F owns this file.

Plans and tracks only: it never launches, stops or watches a run.
"""
from ._stub import actions, pending

STATUSES = ("planned", "ready", "running", "done", "failed", "dropped")


def register(sub, common):
    p = sub.add_parser("experiment", parents=[common], help="experiments planned per project")
    s = actions(p)
    a = s.add_parser("add", parents=[common])
    a.add_argument("project")
    a.add_argument("--title", required=True)
    a.add_argument("--supports", action="append", default=[], help="a claim or hypothesis it supports")
    a.add_argument("--depends", action="append", default=[], help="an experiment id it needs first")
    a.add_argument("--gpu", help="TYPE:COUNT, e.g. A100:4")
    a.add_argument("--hours", type=float)
    a.add_argument("--memory-gb", type=float)
    a.add_argument("--storage-gb", type=float)
    a.add_argument("--start")
    a.add_argument("--end")
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--project")
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("id")
    se = s.add_parser("set", parents=[common])
    se.add_argument("id")
    se.add_argument("--status", choices=STATUSES)
    se.add_argument("--results")
    se.add_argument("--start")
    se.add_argument("--end")
    se.add_argument("--depends", action="append")
    sc = s.add_parser("schedule", parents=[common], help="order, dates back from the deadline, and problems")
    sc.add_argument("project")
    ic = s.add_parser("ics", parents=[common], help="the schedule as a calendar file")
    ic.add_argument("project")
    ic.add_argument("-o", "--out")


def run(args, ctx):
    pending("experiment", args.action)
