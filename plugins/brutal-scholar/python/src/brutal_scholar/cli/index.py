"""index sync | status | drop. WORKSTREAM E owns this file."""
from dataclasses import asdict


def register(sub, common):
    p = sub.add_parser("index", parents=[common], help="the search index (a rebuildable cache)")
    s = p.add_subparsers(dest="action", required=True)
    for name in ("sync", "status", "drop"):
        s.add_parser(name, parents=[common])


def run(args, ctx):
    from ..index import Index
    from ..store import Store
    paths = ctx.paths()
    idx = Index(paths, Store(paths))
    if args.action == "sync":
        return asdict(idx.sync())
    if args.action == "drop":
        idx.drop()
        return {"dropped": True}
    return idx.status()
