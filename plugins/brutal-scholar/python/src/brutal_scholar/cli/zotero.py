"""zotero status|import. WORKSTREAM K2 owns this file.

    zotero status                                  whether Zotero's local API answers on this machine
    zotero import [--collection KEY] [--limit N] [--dry-run]
                                                   read-only import of items as library entries

Read-only through Zotero's local API (127.0.0.1 only, no key). Nothing is written to Zotero.
The work is in `brutal_scholar.zotero`; the report holds item keys, cleaned titles and counts.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("zotero", parents=[common], help="import from Zotero, read-only")
    s = actions(p)
    s.add_parser("status", parents=[common], help="is Zotero's local API reachable")
    i = s.add_parser("import", parents=[common], help="import items as library entries")
    i.add_argument("--collection", help="only this collection key")
    i.add_argument("--limit", type=int, help="at most this many items")
    i.add_argument("--dry-run", action="store_true", help="say what would be imported, change nothing")


def run(args, ctx):
    from .. import zotero
    from ..config import load_config
    if args.action == "status":
        return zotero.status(ctx.paths())
    paths = ctx.paths()
    cfg = load_config(paths)
    data = zotero.import_items(paths, cfg, collection=args.collection, limit=args.limit, dry_run=args.dry_run,
                               say=ctx.progress)
    for note in data.pop("notes", []) or []:
        ctx.warn(note)
    if data["read"] > len(data["items"]):
        ctx.warn(f"Only the first {len(data['items'])} items are listed one by one; the counts cover all "
                 f"{data['read']}.")
    if data["imported"] and not cfg.offline:
        ctx.warn("Zotero's metadata was kept as it is. Run `brutal-scholar resolve --pending` to confirm it "
                 "with arXiv, OpenAlex and Crossref.")
    return data
