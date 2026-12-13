"""watcher run|status. WORKSTREAM K2 owns this file.

    watcher run [--once] [--dry-run]   one pass: ingest new or changed PDFs in the configured
                                       paper folders, and move new seeds from the drop folder to
                                       the idea inbox; what it did, as one JSON object
    watcher status                     the folders watched, the last pass and what it found

A pass is what a scheduled task runs. Nothing here creates a scheduled task; the
library-watch skill sets one up only after the user says yes.
"""
from ._stub import actions, pending


def register(sub, common):
    p = sub.add_parser("watcher", parents=[common], help="the folder watcher")
    s = actions(p)
    r = s.add_parser("run", parents=[common], help="one pass over the watched folders")
    r.add_argument("--once", action="store_true", help="one pass, then exit (the default)")
    r.add_argument("--dry-run", action="store_true", help="say what a pass would do, change nothing")
    s.add_parser("status", parents=[common], help="the folders watched and the last pass")


def run(args, ctx):
    pending("watcher", args.action)
