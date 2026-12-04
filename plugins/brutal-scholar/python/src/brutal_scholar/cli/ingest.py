"""ingest [roots] [--offline]. WORKSTREAM G owns this file."""
from pathlib import Path


def register(sub, common):
    p = sub.add_parser("ingest", parents=[common], help="scan folders and add papers to the library")
    p.add_argument("roots", nargs="*", help="folders to scan (default: the configured paper folders)")
    p.add_argument("--offline", action="store_true", help="never contact a source")
    p.add_argument("--no-index", action="store_true", help="skip the index sync at the end")


def run(args, ctx):
    from ..config import load_config
    from ..errors import UsageError
    from ..ingest import ingest
    paths = ctx.paths().ensure()
    cfg = load_config(paths)
    roots = [Path(r) for r in (args.roots or cfg.paper_folders)]
    if not roots:
        raise UsageError("No folders to scan.", "Pass folders, or set paper folders in setup.")
    missing = [str(r) for r in roots if not r.is_dir()]
    if missing:
        raise UsageError(f"Not a folder: {', '.join(missing)}", "Check the path.")
    return ingest(paths, roots, offline=args.offline or cfg.offline, config=cfg, progress=ctx.progress,
                  sync_index=not args.no_index)
