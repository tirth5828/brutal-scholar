"""venue refresh | find | show | accepted | brief | filter | watch. WORKSTREAM B owns this file.

Venue facts from ccfddl (deadlines, ranks, sourced acceptance rates) and dblp
SPARQL (accepted papers). Policies and formats come from the venue's own pages,
read by the venue-intel skill. The logic lives in `brutal_scholar.venues`.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("venue", parents=[common], help="venue data, briefs and the deadline watch list")
    s = actions(p)
    r = s.add_parser("refresh", parents=[common], help="fetch ccfddl's venue data (cached for 7 days)")
    r.add_argument("--force", action="store_true")
    fi = s.add_parser("find", parents=[common], help="venues whose name matches")
    fi.add_argument("text")
    sh = s.add_parser("show", parents=[common], help="dates, ranks and acceptance history of one venue")
    sh.add_argument("key")
    sh.add_argument("--year", type=int)
    ac = s.add_parser("accepted", parents=[common], help="accepted papers of one edition, from dblp")
    ac.add_argument("key")
    ac.add_argument("--year", type=int, required=True)
    ac.add_argument("-k", type=int, default=30, help="how many papers to return (a spread of the main track)")
    ac.add_argument("--all-tracks", action="store_true",
                    help="keep Findings, workshop, demo, industry and student papers too")
    ac.add_argument("--topic", default="", help="a few key words: papers whose titles share most of them come "
                                                "first (ranked on this machine; never sent)")
    ac.add_argument("--as-leads", action="store_true", help="add them to the library as venue-tagged leads")
    ac.add_argument("--no-index", action="store_true", help="with --as-leads: skip the index sync")
    b = s.add_parser("brief", parents=[common], help="where the venue brief lives, and whether it is stale")
    b.add_argument("key")
    b.add_argument("--year", type=int, required=True)
    b.add_argument("--track", default="")
    fl = s.add_parser("filter", parents=[common], help="venues that pass the hard constraints")
    fl.add_argument("--within-days", type=int)
    fl.add_argument("--rank-floor", choices=("A*", "A", "B", "C"))
    fl.add_argument("--ccf-floor", choices=("A", "B", "C"))
    fl.add_argument("--virtual", action="store_true", help="only venues with a virtual option known")
    fl.add_argument("--field", help="ccfddl's field code, such as AI, DB or CG")
    fl.add_argument("--limit", type=int, default=60, help="the most venues to return (default 60)")
    w = s.add_parser("watch", parents=[common], help="the deadline watch list")
    ws = w.add_subparsers(dest="watch_action", required=True, parser_class=type(w))
    wa = ws.add_parser("add", parents=[common])
    wa.add_argument("key")
    wa.add_argument("--year", type=int, required=True)
    ws.add_parser("list", parents=[common])
    wc = ws.add_parser("check", parents=[common], help="extensions and approaching dates")
    wc.add_argument("--days", type=int, default=30)
    wset = ws.add_parser("set", parents=[common], help="record a date read from the venue's page")
    wset.add_argument("key")
    wset.add_argument("--year", type=int, required=True)
    wset.add_argument("--date", action="append", required=True, help="NAME=YYYY-MM-DD, e.g. camera_ready=2027-05-01")
    wset.add_argument("--source", required=True, help="the page that states the date")
    wset.add_argument("--title", default="", help="the venue's name, for a venue ccfddl does not list")
    wset.add_argument("--timezone", default="", help="the timezone the page states, such as AoE")


def _year(value):
    from ..errors import UsageError
    if value is not None and not 1900 <= value <= 2100:
        raise UsageError(f"{value} is not a usable year.", "Give the edition's year, such as 2027.")
    return value


def run(args, ctx):
    from .. import venues
    from ..config import load_config
    from ..errors import UsageError

    paths = ctx.paths().ensure()
    config = load_config(paths)
    today = venues.now_date()
    held = {}

    def transport():
        if "t" not in held:
            held["t"] = venues.make_transport(paths, config)
        return held["t"]

    def data(required: bool = True):
        try:
            vd = venues.load(paths, transport, force=bool(getattr(args, "force", False)))
        except venues.VenueDataUnavailable as exc:
            if required:
                raise
            ctx.warn(f"{exc.message} {exc.fix}")
            return None
        for warning in vd.warnings:
            ctx.warn(warning)
        return vd

    unavailable = {"available": False, "source": venues.CONF_URL}
    action = args.action
    year = _year(getattr(args, "year", None))

    if action == "refresh":
        out, warnings = venues.refresh(paths, transport, force=args.force)
        for warning in warnings:
            ctx.warn(warning)
        return out

    if action == "find":
        vd = data(required=False)
        if vd is None:
            return {"query": args.text, "total": 0, "matches": [], "truncated": False, "venue_data": unavailable}
        return {**venues.find(vd, args.text), "venue_data": vd.summary()}

    if action == "show":
        out, warnings = venues.show(data(), args.key, year, today, paths)
        for warning in warnings:
            ctx.warn(warning)
        return out

    if action == "brief":
        return venues.brief_info(paths, data(required=False), args.key, year, args.track, today)

    if action == "filter":
        if args.within_days is not None and args.within_days < 0:
            raise UsageError("--within-days cannot be negative.", "Give the number of days to look ahead.")
        constraints, warnings = venues.merge_constraints(config.venue_constraints, {
            "within_days": args.within_days, "rank_floor": args.rank_floor, "ccf_floor": args.ccf_floor,
            "virtual_required": True if args.virtual else None})
        for warning in warnings:
            ctx.warn(warning)
        vd = data(required=False)
        if vd is None:
            return {"today": today.isoformat(), "constraints": constraints, "field": args.field, "total_passing": 0,
                    "venues": [], "truncated": False, "excluded": {}, "unchecked": [], "venue_data": unavailable}
        out = venues.filter_venues(vd, constraints, today, field_code=args.field, limit=max(1, args.limit))
        return {**out, "venue_data": vd.summary()}

    if action == "accepted":
        if not 1 <= args.k <= 200:
            raise UsageError("-k must be between 1 and 200.", "Ask for fewer papers, such as -k 30.")
        vd = data()
        key, series = vd.get(args.key)
        stream = venues.stream_key(series)
        if not stream:
            raise UsageError(f"ccfddl has no dblp key for {key}, so its accepted papers cannot be listed.",
                             "Find the venue's proceedings on its own site instead.")
        client = venues.dblp_client(transport())
        out, works, warnings = venues.accepted(key, year, args.k, client, stream=stream,
                                               all_tracks=args.all_tracks, topic=(args.topic or "")[:300])
        for warning in warnings:
            ctx.warn(warning)
        if args.as_leads and works:
            from ..ingest import sync_index
            from ..safety import NAME_MAX, clean
            from ..store import Store
            leads = venues.add_leads(paths, works, key=key, year=year, stream=stream,
                                     venue_label=clean(series.get("title"), NAME_MAX) or key.upper())
            if leads["added"] and not args.no_index:
                leads["index"], index_warnings = sync_index(paths, Store(paths), ctx.progress)
                for warning in index_warnings:
                    ctx.warn(warning)
            out["leads"] = leads
        return out

    if action == "watch":
        sub = args.watch_action
        if sub == "list":
            return venues.watch_list(paths, today)
        if sub == "check":
            watched = venues.read_watch(paths)["venues"]
            vd = data(required=False) if watched else None
            return venues.watch_check(paths, vd, args.days, today)
        if sub == "add":
            out, warnings = venues.watch_add(paths, data(), args.key, year, today)
        else:
            out, warnings = venues.watch_set(paths, data(required=False), args.key, year, args.date, args.source,
                                             today, title=args.title, tz=args.timezone)
        for warning in warnings:
            ctx.warn(warning)
        return out

    raise UsageError(f"Unknown action {action!r}.", "Run `brutal-scholar venue --help`.")
