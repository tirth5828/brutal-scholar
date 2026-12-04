"""ingest [roots] [--offline] [--limit N] [--rescan] [--deep-text] | --status | --show-skipped | --forget-skipped PATH.

WORKSTREAM G owns this file. The report holds counts only; no document text is printed.
"""
from pathlib import Path


def register(sub, common):
    p = sub.add_parser("ingest", parents=[common], help="scan folders and add papers to the library",
                       description="Scan folders for papers and add them to the library. Safe to stop and run again: "
                                   "files already settled are skipped without being opened.")
    p.add_argument("roots", nargs="*", help="folders to scan (default: the configured paper folders)")
    p.add_argument("--offline", action="store_true", help="never contact a source")
    p.add_argument("--no-index", action="store_true", help="skip the index sync at the end")
    p.add_argument("--limit", type=int, default=None, metavar="N",
                   help="open at most N files in this run (with --show-skipped: list at most N)")
    p.add_argument("--deep-text", action="store_true",
                   help="also store arXiv's own HTML text for arXiv papers (one paced request each; never offline)")
    p.add_argument("--rescan", action="store_true",
                   help="revisit every file the library knows: mark gone files missing, read changed ones again")
    p.add_argument("--status", action="store_true",
                   help="counts from the journal, the quarantine and the skip list; scans nothing")
    p.add_argument("--show-skipped", action="store_true", help="list the files skipped as personal (path and reason)")
    p.add_argument("--forget-skipped", action="append", default=[], metavar="PATH",
                   help="take a file off the skip list so the next ingest looks at it again (repeatable)")


def run(args, ctx):
    from .. import ingest as ing
    from ..config import load_config
    from ..errors import UsageError
    from ..journal import abs_path
    paths = ctx.paths().ensure()
    if args.limit is not None and args.limit < 0:
        raise UsageError("--limit must be zero or more.", "Pass a number such as --limit 200.")
    if args.status:
        return ing.status(paths)
    if args.show_skipped:
        return ing.list_skipped(paths, limit=args.limit)
    cfg = load_config(paths)
    if args.forget_skipped:
        return ing.forget_skipped(paths, args.forget_skipped, config=cfg)
    roots = [Path(abs_path(r)) for r in (args.roots or cfg.paper_folders)]
    if not roots and not args.rescan:
        raise UsageError("No folders to scan.", "Pass folders, or set paper folders in setup.")
    missing = [str(r) for r in roots if not r.is_dir()]
    if missing and args.roots:
        raise UsageError(f"Not a folder: {', '.join(missing)}", "Check the path.")
    for m in missing:                     # a configured folder on a drive that is not connected: scan the rest
        ctx.warn(f"The paper folder {m} is not there; it was left out of this run.")
    roots = [r for r in roots if r.is_dir()]
    if not roots and not args.rescan:
        raise UsageError("None of the configured paper folders exists.", "Pass a folder, or fix them in setup.")
    offline = bool(args.offline or cfg.offline)
    if args.deep_text and offline:
        ctx.warn("--deep-text needs the network; this run is offline, so only the PDF text was stored.")
    report = ing.ingest(paths, roots, offline=offline, config=cfg, progress=ctx.progress,
                        sync_index=not args.no_index, limit=args.limit, rescan=args.rescan,
                        deep_text=args.deep_text and not offline)
    for note in report.pop("notes", []):
        ctx.warn(note)
    waiting = report.get("quarantine") or 0
    if waiting:
        ctx.warn(f"{waiting} file{' waits' if waiting == 1 else 's wait'} for an answer: "
                 "run `brutal-scholar quarantine list`.")
    if not report.get("complete", True):
        ctx.warn("The --limit was reached before every file was looked at; run ingest again to continue.")
    return report
