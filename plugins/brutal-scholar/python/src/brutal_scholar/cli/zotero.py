"""zotero status|import. WORKSTREAM K2 owns this file.

    zotero status                                  whether Zotero's local API answers on this machine
    zotero import [--collection KEY] [--limit N] [--dry-run]
                                                   read-only import of items as library entries

Read-only through Zotero's local API (127.0.0.1 only, no key). Nothing is written to Zotero.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("zotero", parents=[common], help="import from Zotero, read-only")
    s = actions(p)
    s.add_parser("status", parents=[common], help="is Zotero's local API reachable")
    i = s.add_parser("import", parents=[common], help="import items as library entries")
    i.add_argument("--collection", help="only this collection key")
    i.add_argument("--limit", type=int, help="at most this many items")
    i.add_argument("--dry-run", action="store_true", help="say what would be imported, change nothing")


def run(args, ctx):
    pending("zotero", args.action)
