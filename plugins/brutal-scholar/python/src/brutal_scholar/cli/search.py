"""search <query|-> [-k] [--kind] [--project] [--year] [--venue] [--mode] [--like REF]. WORKSTREAM E owns this file.

Every hit is `Entry.summary()` plus the score and the matched text through
`safety.clean`: no raw document text leaves this command.
"""
import sys

K_MIN, K_MAX, K_DEFAULT = 1, 100, 10
QUERY_MAX = 4000        # characters; the model reads about 512 tokens of it anyway


def register(sub, common):
    from ..model import KINDS
    p = sub.add_parser("search", parents=[common], help="search the library by meaning or by exact words")
    p.add_argument("query", nargs="*", help="the query, or - to read it from stdin")
    p.add_argument("-k", type=int, default=K_DEFAULT, help=f"how many papers to return ({K_MIN} to {K_MAX})")
    p.add_argument("--kind", action="append", default=[], choices=KINDS, help="only this kind (repeatable)")
    p.add_argument("--project", help="only entries linked to this project")
    p.add_argument("--year", help="a year (2021) or a range (2019-2023)")
    p.add_argument("--venue", help="only venues containing this text")
    p.add_argument("--mode", choices=("vector", "exact", "both"), default="vector",
                   help="vector: by meaning (default). exact: an identifier, or exact words. both: two separate lists")
    p.add_argument("--like", metavar="ENTRY", help="more like this entry (an id or slug) instead of a query")


def _shape(hits, store, ctx):
    from ..errors import NotFound
    from ..safety import clean
    out, behind = [], 0
    for h in hits:
        try:
            e = store.get(h.entry_id)
        except NotFound:
            behind += 1            # the entry left the library after the last sync
            continue
        out.append({**e.summary(), "score": h.score, "matched": {"tier": h.tier, "text": clean(h.text)}})
    if behind:
        ctx.warn(f"{behind} hit(s) point at entries no longer in the library. Run `brutal-scholar index sync`.")
    return out


def run(args, ctx):
    from ..errors import UsageError
    from ..index import Index
    from ..safety import clean
    from ..store import Store
    k = args.k
    if not K_MIN <= k <= K_MAX:
        k = max(K_MIN, min(K_MAX, k))
        ctx.warn(f"-k must be between {K_MIN} and {K_MAX}; using {k}.")
    query = " ".join(args.query)
    if query.strip() == "-":
        query = sys.stdin.read()
    query = " ".join(query.split())
    if len(query) > QUERY_MAX:
        query = query[:QUERY_MAX]
        ctx.warn(f"The query was cut to {QUERY_MAX} characters.")
    filters = {"kind": args.kind or None, "project": args.project, "year": args.year, "venue": args.venue}

    if args.like:
        if query:
            raise UsageError("Give a query or --like, not both.", "Drop the query to get papers like that entry.")
        if args.mode != "vector":
            raise UsageError("--like compares by meaning, so it has no exact mode.", "Drop --mode.")
        paths = ctx.paths()
        store = Store(paths)
        idx = Index(paths, store)
        source = store.get(args.like)
        return {"like": {"id": source.id, "title": source.summary()["title"]}, "mode": "like",
                "hits": _shape(idx.similar(args.like, k=k, filters=filters), store, ctx)}

    if not query:
        raise UsageError("The query is empty.", "Pass a query, - to read it from stdin, or --like <entry>.")
    paths = ctx.paths()
    store = Store(paths)
    idx = Index(paths, store)
    shown = clean(query, 300)
    if args.mode == "both":     # two labelled lists; never fused (fusing lowered recall in the bake-off)
        return {"query": shown, "mode": "both",
                "vector": _shape(idx.search(query, k=k, filters=filters, mode="vector"), store, ctx),
                "exact": _shape(idx.search(query, k=k, filters=filters, mode="exact"), store, ctx)}
    return {"query": shown, "mode": args.mode,
            "hits": _shape(idx.search(query, k=k, filters=filters, mode=args.mode), store, ctx)}
