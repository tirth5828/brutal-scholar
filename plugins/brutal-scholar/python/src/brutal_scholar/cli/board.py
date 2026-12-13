"""board build. WORKSTREAM F owns this file.

One page across all projects, built from the plain files. Ideas appear by opaque
id and state only; no draft text or review finding ever appears.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("board", parents=[common], help="the research board")
    s = actions(p)
    b = s.add_parser("build", parents=[common], help="board/board.json and board/board.html")
    b.add_argument("--out", help="another folder for the page")


def run(args, ctx):
    pending("board", args.action)
