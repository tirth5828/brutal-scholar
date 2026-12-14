"""sources search | refs | cites | get | fetch | budget. WORKSTREAM A owns this file.

Online paper sources, key-free: OpenAlex, arXiv, Crossref, CORE and dblp (SPARQL).
Only short queries leave the machine; --embargo sends nothing at all.

    sources search <query|-> [--source NAME ...] [-k N] [--year RANGE] [--purpose TAG] [--embargo]
    sources refs <id> [-k N] [--purpose TAG]     works this one cites (OpenAlex)
    sources cites <id> [-k N] [--purpose TAG]    works citing this one (OpenAlex)
    sources get <id> [--purpose TAG]             one work: metadata, abstract, open-access link
    sources fetch <id> [--purpose TAG]           an open-access PDF into papers/, with page-anchored text
    sources budget                               what each source allows now; sends nothing

Every request is written to the data folder's logs/outbound.jsonl. When the purpose tag is a
review's (`review-<draft-slug>-<folder date>`), it is also written to that review folder's
outbound.jsonl, so the folder shows everything sent for the review.

A source that cannot answer now is listed under `deferred` and the command still
exits 0. A query over 300 characters is a usage error (exit 2), so a draft passage
or an idea's text is never sent. The work itself lives in `discover.py`.
"""
import sys

from ._stub import actions

SOURCES = ("openalex", "arxiv", "crossref", "core", "dblp")


def register(sub, common):
    p = sub.add_parser("sources", parents=[common], help="search the online paper sources (no key)")
    s = actions(p)
    se = s.add_parser("search", parents=[common], help="search the sources; merged, with what was deferred")
    se.add_argument("query", nargs="?", help="a short query, or - to read it from standard input")
    se.add_argument("--source", action="append", choices=SOURCES, help="only this source (repeatable)")
    se.add_argument("-k", type=int, default=10, help="results per source")
    se.add_argument("--year", help="a year or a range such as 2019-2023")
    se.add_argument("--purpose", default="", help="a tag for the outbound log, such as a review or idea id")
    se.add_argument("--embargo", action="store_true", help="send nothing; report what would have been searched")
    for name, text in (("refs", "works this one cites"), ("cites", "works that cite this one")):
        r = s.add_parser(name, parents=[common], help=text)
        r.add_argument("id", help="a DOI, arXiv ID or OpenAlex ID")
        r.add_argument("-k", type=int, default=25)
        r.add_argument("--purpose", default="")
    g = s.add_parser("get", parents=[common], help="one work with its abstract and open-access link")
    g.add_argument("id", help="a DOI, arXiv ID or OpenAlex ID")
    g.add_argument("--purpose", default="")
    f = s.add_parser("fetch", parents=[common], help="download an open-access PDF and its page-anchored text")
    f.add_argument("id", help="a DOI, arXiv ID or OpenAlex ID")
    f.add_argument("--purpose", default="")
    s.add_parser("budget", parents=[common], help="searches left today (OpenAlex) and each source's pace")


def _deferral_warning(ctx, deferred) -> None:
    if deferred:
        names = ", ".join(sorted({d["source"] for d in deferred}))
        ctx.warn(f"Deferred for now: {names}. The other sources' results are here; run the same command later "
                 "to fill the gap, and report the deferred searches as not run.")


def _unchecked(data) -> bool:
    """Did `get` answer from the preprint alone because OpenAlex, which knows the published version, was
    deferred? Then no DOI-registered record (OpenAlex or Crossref) is among the work's sources."""
    deferred = any(d.get("source") == "openalex" and d.get("step") == "the work" for d in data.get("deferred") or [])
    sources = set((data.get("work") or {}).get("sources") or [])
    return deferred and not sources & {"openalex", "crossref"}


def _transport(paths, purpose: str):
    """The real transport, tagged with the purpose. A review's tag also logs into that review's folder."""
    from .. import discover
    from ..config import load_config
    from ..review import logged_for
    inner = discover.transport_for(paths, load_config(paths))
    return discover.Tagged(logged_for(paths, purpose, inner), purpose)


def run(args, ctx):
    from .. import discover
    from ..config import load_config
    from ..errors import UsageError

    if args.action == "search":
        query = args.query
        if query is None:
            raise UsageError("No query was given.", 'Give a few keywords: `brutal-scholar sources search '
                                                    '"graph oversmoothing" --json`, or - to read them from stdin.')
        if query.strip() == "-":
            query = sys.stdin.read()
        query = discover.check_query(query)              # before anything else: a long text never goes further
        years = discover.parse_years(args.year)
        k = discover.clamp_k(args.k, ctx.warn)
        names = args.source or list(discover.DEFAULT_SOURCES)
        if args.embargo:
            return discover.search(query, sources=names, k=k, years=years, embargo=True)
        paths = ctx.paths().ensure()
        transport = _transport(paths, args.purpose)
        data = discover.search(query, transport=transport, sources=names, k=k, years=years,
                               library=discover.library_finder(paths))
        _deferral_warning(ctx, data["deferred"])
        return data

    if args.action == "budget":
        paths = ctx.paths().ensure()
        return discover.budget(discover.transport_for(paths, load_config(paths)))

    discover.parse_id(args.id)                           # a malformed ID is a usage error before any request
    paths = ctx.paths().ensure()
    transport = _transport(paths, args.purpose)
    if args.action in ("refs", "cites"):
        k = discover.clamp_k(args.k, ctx.warn, 1, 200)
        data = discover.citations(args.action, args.id, transport=transport, k=k,
                                  library=discover.library_finder(paths))
        if not data["found"] and not data["deferred"]:
            ctx.warn("OpenAlex does not know this work, so its citations cannot be listed.")
    elif args.action == "get":
        data = discover.get_work(args.id, transport=transport, library=discover.library_finder(paths))
        if not data["found"] and not data["deferred"]:
            ctx.warn("No source knows this identifier. Check it, or find the paper with `sources search`.")
        if data["found"] and _unchecked(data):
            ctx.warn("The published version was not checked: OpenAlex could not answer and no publisher DOI was "
                     "known, so the venue and year are the arXiv preprint's and may change. Run the same command "
                     "later before citing the venue and year.")
    else:                                                # fetch
        data = discover.fetch(args.id, paths=paths, transport=transport)
        if not data["fetched"]:
            ctx.warn(f"Not fetched: {data.get('reason', 'no reason given')}. Use the abstract and mark the paper "
                     "abstract only.")
    _deferral_warning(ctx, data.get("deferred") or [])
    return data
