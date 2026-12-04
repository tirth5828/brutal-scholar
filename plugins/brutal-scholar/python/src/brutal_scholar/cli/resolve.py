"""resolve --pending [--limit N] [--offline] [--retry] [ref ...]. WORKSTREAM C owns this file.

Looks up metadata for entries that still wait for it: those whose resolve state is
`local` or `deferred` (with --retry also `failed` and `skipped`), or the entries named.
It respects the privacy gate and the OpenAlex budget, writes each changed entry
through the Store, and reports counts by state. Entries are shown through
`Entry.summary()` only.
"""

SHOWN = 50


def register(sub, common):
    p = sub.add_parser("resolve", parents=[common], help="look up metadata for entries that are still pending")
    p.add_argument("refs", nargs="*", help="entry ids or slugs (default: use --pending)")
    p.add_argument("--pending", action="store_true", help="every entry whose lookup has not been done yet")
    p.add_argument("--limit", type=int, default=None, help="look up at most N entries in this run")
    p.add_argument("--offline", action="store_true", help="never contact a source (local BibTeX only)")
    p.add_argument("--retry", action="store_true", help="with --pending: also entries that failed or were skipped")


def _order(entry):
    """Own papers first, then entries with an identifier (cheap, exact), then title-only ones."""
    ids = entry.ids
    return (entry.kind != "own-paper", not ids.arxiv, not (ids.doi or ids.acl or ids.openalex), entry.created, entry.id)


def run(args, ctx):
    from ..config import load_config
    from ..errors import UsageError
    from ..http import OPENALEX_HOST, may_lookup
    from ..localbib import LocalBib
    from ..resolve import apply_resolved, default_sources, resolve
    from ..safety import clean
    from ..sources import budget_left
    from ..store import Store, dump_entry

    if not args.pending and not args.refs:
        raise UsageError("Nothing to resolve.", "Pass --pending, or entry ids.")
    if args.limit is not None and args.limit < 1:
        raise UsageError("--limit must be at least 1.", "Leave it out to resolve everything pending.")
    paths = ctx.paths()
    config = load_config(paths)
    offline = bool(args.offline or config.offline)
    store = Store(paths)

    if args.refs:
        todo = [store.get(ref) for ref in args.refs]
    else:
        states = {"local", "deferred"} | ({"failed", "skipped"} if args.retry else set())
        todo = sorted((e for e in store.iter_entries() if not e.merged_into and e.resolve_state in states), key=_order)
    pending_total = len(todo)
    if args.limit is not None:
        todo = todo[:args.limit]

    sources = None if offline else default_sources(paths, config)
    localbib = LocalBib(config.bib_files)
    if sources is not None:                      # one arXiv request for up to 20 IDs, instead of one each
        wanted = [e.ids.arxiv for e in todo if e.ids.arxiv and may_lookup(e, config)]
        if len(wanted) > 1:
            ctx.progress(f"asking arXiv for {len(wanted)} records")
            sources.arxiv.by_ids(wanted)

    counts = {"resolved": 0, "deferred": 0, "skipped": 0, "failed": 0, "local": 0}
    shown, changed = [], 0
    for n, entry in enumerate(todo, 1):
        before = dump_entry(entry)
        result = resolve(entry, sources=sources, config=config, offline=offline, localbib=localbib)
        counts[result.state] = counts.get(result.state, 0) + 1
        entry = apply_resolved(entry, result)
        if dump_entry(entry) != before:
            store.update(entry)
            changed += 1
        if len(shown) < SHOWN:
            shown.append({**entry.summary(), "resolve_state": result.state, "note": clean(result.note, 200)})
        if n % 10 == 0:
            ctx.progress(f"{n} of {len(todo)} looked up, {counts['resolved']} resolved")

    data = {"pending": pending_total, "considered": len(todo), "changed": changed, "counts": counts,
            "offline": offline, "entries": shown}
    if sources is not None:
        transport = sources.transport
        sent = getattr(transport, "requests", None)
        data["requests"] = sent if isinstance(sent, int) else None
        data["openalex_searches_left"] = budget_left(transport, OPENALEX_HOST)
        if counts["deferred"]:
            ctx.warn(f"{counts['deferred']} lookups were postponed (budget, rate limit or network). "
                     "Run `brutal-scholar resolve --pending` again later.")
    if changed:
        ctx.warn("Entries changed. Run `brutal-scholar index sync` to refresh search.")
    return data
