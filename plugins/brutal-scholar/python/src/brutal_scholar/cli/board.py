"""board build. WORKSTREAM F owns this file.

    board build [--out DIR]     board/board.json and board/board.html; returns the order with reasons

One page across all projects, built from the plain files. Ideas appear by opaque
id and state only; no draft text or review finding ever appears. `--out` writes
a copy of both files to another folder as well.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("board", parents=[common], help="the research board")
    s = actions(p)
    b = s.add_parser("build", parents=[common], help="board/board.json and board/board.html")
    b.add_argument("--out", help="another folder for the page")


def run(args, ctx):
    from .. import board
    return board.build(ctx.paths(), out=args.out, warn=ctx.warn)
