"""graph refs|cited-by|among. WORKSTREAM K1 owns this file.

    graph refs <entry> [--refresh]     the works this entry cites, stored in its refs.json, each
                                       marked when it is already in the library
    graph cited-by <entry> [-k N]      who cites this entry ("who cites my paper"), library marked
    graph among <entry>                which of this entry's references cite each other

Every request goes through the sources layer (http.HttpTransport), within the OpenAlex budget.
A source that cannot answer now is listed under `deferred` and the command still exits 0.
The work itself lives in `neighbourhood.py`.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("graph", parents=[common], help="the citation neighbourhood of an entry")
    s = actions(p)
    r = s.add_parser("refs", parents=[common], help="the works this entry cites (refs.json)")
    r.add_argument("entry", help="entry slug or id")
    r.add_argument("--refresh", action="store_true", help="look them up again")
    c = s.add_parser("cited-by", parents=[common], help="works that cite this entry")
    c.add_argument("entry", help="entry slug or id")
    c.add_argument("-k", type=int, default=25, help="at most this many")
    a = s.add_parser("among", parents=[common], help="which of this entry's references cite each other")
    a.add_argument("entry", help="entry slug or id")


def _warn_deferred(ctx, deferred) -> None:
    if not deferred:
        return
    if any(str(d.get("reason", "")).startswith("offline") for d in deferred):
        ctx.warn("Sources are switched off (offline), so nothing was looked up. Say so, and show only what the "
                 "library already holds.")
        return
    reasons = ", ".join(sorted({str(d.get("reason") or "no reason given") for d in deferred}))
    ctx.warn(f"Deferred for now ({reasons}). What could be looked up is here; run the same command later "
             "(tomorrow, when the OpenAlex budget is spent) to fill the gap, and report the rest as not looked up.")


def run(args, ctx):
    from .. import neighbourhood as nb
    from ..config import load_config

    paths = ctx.paths().ensure()
    config = load_config(paths)
    if args.action == "refs":
        data = nb.refs(paths, config, args.entry, refresh=args.refresh)
        if data["found"] is False and not data["deferred"]:
            ctx.warn("OpenAlex does not know this work, so its references cannot be listed.")
        elif data["count"] and not data["complete"]:
            ctx.warn(f"OpenAlex lists {data['total']} references; the first {data['count']} (most cited first) are "
                     "here. Say the list is not complete.")
    elif args.action == "cited-by":
        data = nb.cited_by(paths, config, args.entry, k=args.k, warn=ctx.warn)
        if data["found"] is False and not data["deferred"]:
            ctx.warn("OpenAlex does not know this work, so the works citing it cannot be listed.")
    else:
        data = nb.among(paths, config, args.entry)
        if data["unchecked"]:
            ctx.warn(f"{len(data['unchecked'])} references have no OpenAlex ID, so their own references were not "
                     "checked.")
    _warn_deferred(ctx, data["deferred"])
    return data
