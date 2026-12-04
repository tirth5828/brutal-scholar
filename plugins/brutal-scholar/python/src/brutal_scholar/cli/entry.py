"""entry show | list | set. WORKSTREAM A owns this file."""


def register(sub, common):
    p = sub.add_parser("entry", parents=[common], help="read and edit library entries")
    s = p.add_subparsers(dest="action", required=True)
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("ref", help="an entry id or slug")
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--kind")
    ls.add_argument("--limit", type=int, default=50)
    st = s.add_parser("set", parents=[common])
    st.add_argument("ref")
    st.add_argument("field")
    st.add_argument("value")


def run(args, ctx):
    from ..errors import NotImplementedYet
    from ..store import Store
    store = Store(ctx.paths())
    if args.action == "show":
        e = store.get(args.ref)
        return {**e.to_front_matter(), "body": e.body}
    if args.action == "list":
        items = [e.summary() for e in store.iter_entries() if not e.merged_into and (not args.kind or e.kind == args.kind)]
        return {"total": len(items), "entries": items[: args.limit]}
    raise NotImplementedYet("entry set is not built yet.", "Workstream A.")
