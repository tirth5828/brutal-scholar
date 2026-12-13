"""entry show | list | set. WORKSTREAM A owns this file.

    entry show <ref>                                   the full entry, by id or slug
    entry list [--kind K] [--project P] [--status S] [--limit N] [--offset N]
    entry set <ref> status <unread|skimmed|read|studied>
    entry set <ref> kind <own-paper|draft|reference|lead>      (confirms the kind)
    entry set <ref> project +name | -name                      (add or remove)
    entry set <ref> note <text>                                (appended under today's date)

Everything printed comes from Entry.view() or Entry.summary(), never from the raw
front matter (see safety.py). Those two clean every field they return, so nothing
is stripped again here.
"""
import re


def register(sub, common):
    p = sub.add_parser("entry", parents=[common], help="read and edit library entries")

    class _Parser(type(p)):
        """Lets `entry set <ref> project -name` through.

        argparse reads a word that starts with one dash as an option. For `set`,
        such a word is the value, so it is handed over after a `--`.
        """
        dash_values = False

        def parse_known_args(self, args=None, namespace=None):
            if self.dash_values and args is not None and "--" not in args:
                loose = [a for a in args if re.match(r"-[^-]", a) and a not in self._option_string_actions]
                if loose:
                    args = [a for a in args if a not in loose] + ["--", *loose]
            return super().parse_known_args(args, namespace)

    s = p.add_subparsers(dest="action", required=True, parser_class=_Parser)
    sh = s.add_parser("show", parents=[common], help="the full entry")
    sh.add_argument("ref", help="an entry id or slug")
    ls = s.add_parser("list", parents=[common], help="entries, in slug order")
    ls.add_argument("--kind", help="own-paper, draft, reference or lead")
    ls.add_argument("--project", help="only entries in this project")
    ls.add_argument("--status", help="unread, skimmed, read or studied")
    ls.add_argument("--limit", type=int, default=50)
    ls.add_argument("--offset", type=int, default=0)
    st = s.add_parser("set", parents=[common], help="change status, kind, project or add a note")
    st.dash_values = True
    st.add_argument("ref", help="an entry id or slug")
    st.add_argument("field", help="status, kind, project or note")
    st.add_argument("value", nargs="+", help="the new value; for project, +name adds and -name removes")


def run(args, ctx):
    from ..errors import UsageError
    from ..model import KINDS, READING_STATUSES
    from ..safety import clean
    from ..store import Store
    store = Store(ctx.paths())

    def resolved(ref):
        entry = store.get(ref)
        if ref != entry.id and ref.casefold() != entry.slug.casefold():
            ctx.warn(f"{clean(ref, 80)} was merged into {entry.id} ({entry.slug}); this is that entry.")
        return entry

    if args.action == "show":
        entry = resolved(args.ref)
        data = entry.view()
        folder = ctx.paths().library / entry.slug      # the library extras: a summary card and refs.json
        data["card"] = (folder / "card.md").is_file()
        data["refs"] = (folder / "refs.json").is_file()
        return data

    if args.action == "list":
        kind = (args.kind or "").strip().lower() or None
        status = (args.status or "").strip().lower() or None
        project = (args.project or "").strip().casefold() or None
        if kind and kind not in KINDS:
            raise UsageError(f"{clean(kind, 40)!r} is not a kind of entry.", f"Use --kind with one of: {', '.join(KINDS)}.")
        if status and status not in READING_STATUSES:
            raise UsageError(f"{clean(status, 40)!r} is not a reading status.",
                             f"Use --status with one of: {', '.join(READING_STATUSES)}.")
        if args.limit < 0 or args.offset < 0:
            raise UsageError("--limit and --offset cannot be negative.", "Use --limit 50 --offset 0 for the first page.")
        matching = [e for e in store.iter_entries()
                    if (not kind or e.kind == kind) and (not status or e.status == status)
                    and (not project or project in {p.casefold() for p in e.projects})]
        page = matching[args.offset: args.offset + args.limit]
        return {"total": len(matching), "offset": args.offset, "limit": args.limit,
                "entries": [e.summary() for e in page]}

    # set
    resolved(args.ref)
    return store.set_field(args.ref, args.field, " ".join(args.value)).view()
