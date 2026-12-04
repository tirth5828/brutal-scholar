"""index sync | status | drop. WORKSTREAM E owns this file."""
from dataclasses import asdict


def register(sub, common):
    p = sub.add_parser("index", parents=[common], help="the search index (a rebuildable cache)")
    s = p.add_subparsers(dest="action", required=True)
    sy = s.add_parser("sync", parents=[common], help="make the index match the library; only changed entries are rewritten")
    sy.add_argument("--rebuild", action="store_true", help="drop the index first and build it again from the plain files")
    sy.add_argument("--dry-run", action="store_true", help="report what a sync would do and write nothing")
    sy.add_argument("--threads", type=int, help="threads for the embedding model (default: all cores)")
    s.add_parser("status", parents=[common], help="whether the index exists and matches the current model and recipe")
    s.add_parser("drop", parents=[common], help="delete the index (the library's plain files are not touched)")


def run(args, ctx):
    import os

    from ..embed import THREADS_ENV
    from ..errors import UsageError
    from ..index import Index
    from ..store import Store
    paths = ctx.paths()
    idx = Index(paths, Store(paths))
    if args.action == "sync":
        if args.threads is not None:
            if args.threads < 1:
                raise UsageError("--threads must be 1 or more.", "Leave it out to use all cores.")
            os.environ[THREADS_ENV] = str(args.threads)
        if args.rebuild and not args.dry_run:
            idx.drop()
        report = asdict(idx.sync(progress=ctx.progress, dry_run=args.dry_run))
        if args.rebuild:
            report["rebuilt"] = True
        if args.dry_run:
            report["dry_run"] = True
        for w in report.get("warnings", []):
            ctx.warn(w)
        return report
    if args.action == "drop":
        idx.drop()
        return {"dropped": True}
    return idx.status()
