"""search <query|-> [-k] [--kind] [--project] [--year] [--venue] [--mode]. WORKSTREAM E owns this file."""
import sys


def register(sub, common):
    p = sub.add_parser("search", parents=[common], help="search the library by meaning or exact words")
    p.add_argument("query", nargs="+", help="the query, or - to read it from stdin")
    p.add_argument("-k", type=int, default=10)
    p.add_argument("--kind", action="append", default=[])
    p.add_argument("--project")
    p.add_argument("--year", help="a year (2021) or a range (2019-2023)")
    p.add_argument("--venue")
    p.add_argument("--mode", choices=("vector", "exact", "both"), default="vector")


def _hits(idx, store, query, k, filters, mode):
    from ..safety import clean
    out = []
    for h in idx.search(query, k=k, filters=filters, mode=mode):
        e = store.get(h.entry_id)
        out.append({**e.summary(), "score": h.score, "matched": {"tier": h.tier, "text": clean(h.text)}})
    return out


def run(args, ctx):
    from ..errors import UsageError
    from ..index import Index
    from ..store import Store
    query = " ".join(args.query)
    if query.strip() == "-":
        query = sys.stdin.read()
    query = query.strip()
    if not query:
        raise UsageError("The query is empty.", "Pass a query, or - to read it from stdin.")
    paths = ctx.paths()
    store = Store(paths)
    idx = Index(paths, store)
    filters = {"kind": args.kind or None, "project": args.project, "year": args.year, "venue": args.venue}
    if args.mode == "both":
        return {"query": query, "vector": _hits(idx, store, query, args.k, filters, "vector"),
                "exact": _hits(idx, store, query, args.k, filters, "exact")}
    return {"query": query, "mode": args.mode, "hits": _hits(idx, store, query, args.k, filters, args.mode)}
