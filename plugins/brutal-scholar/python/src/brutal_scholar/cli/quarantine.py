"""quarantine list [--limit] | answer <index|path|folder>... --as paper|not-paper|personal [--remember ...].

WORKSTREAM G owns this file. The quarantine holds the files ingest was unsure about.
An answer is recorded once and becomes a rule, so the same kind of file is never asked about again.
"""


def register(sub, common):
    p = sub.add_parser("quarantine", parents=[common], help="files ingest was unsure about: list | answer")
    s = p.add_subparsers(dest="action", required=True)
    ls = s.add_parser("list", parents=[common], help="the files waiting for an answer, with ingest's guess and reasons")
    ls.add_argument("--limit", type=int, default=50)
    an = s.add_parser("answer", parents=[common], help="say what quarantined files are",
                      description="Answer for one or more quarantined files. Indexes are positions in the current "
                                  "`quarantine list`; they shift after an answer, so give several at once.")
    an.add_argument("refs", nargs="*", metavar="index|path|folder",
                    help="indexes from `quarantine list`, file paths, or a folder (every quarantined file under it)")
    an.add_argument("--as", dest="as_kind", required=True, choices=("paper", "not-paper", "personal"))
    an.add_argument("--remember", choices=("file", "folder", "pattern"), default=None,
                    help="what to learn: this file (default), its whole folder, or files named like it")
    an.add_argument("--pattern", default=None, metavar="GLOB",
                    help="the file-name pattern to remember (default: the file's name with numbers as *)")
    an.add_argument("--all", dest="everything", action="store_true", help="answer for every quarantined file")
    an.add_argument("--offline", action="store_true", help="never contact a source for a file answered as a paper")
    an.add_argument("--no-index", action="store_true", help="skip the index sync")


def run(args, ctx):
    from .. import ingest as ing
    from ..config import load_config
    paths = ctx.paths().ensure()
    if args.action == "list":
        return ing.list_quarantine(paths, limit=args.limit)
    cfg = load_config(paths)
    report = ing.answer_quarantine(paths, args.refs, as_kind=args.as_kind, remember=args.remember,
                                   pattern=args.pattern, everything=args.everything,
                                   offline=args.offline or cfg.offline, config=cfg, progress=ctx.progress,
                                   sync_index=not args.no_index)
    for note in report.pop("notes", []):
        ctx.warn(note)
    return report
