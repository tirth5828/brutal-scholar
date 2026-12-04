"""scan --census [folders...]. WORKSTREAM B owns this file.

Looks at folders without adding anything: names, counts and paths only. No PDF
is opened and no file's contents are read, so setup can run it on any folder,
before a data folder exists. With a data folder, its rules are honoured and its
configured paper folders are the default.
"""
from pathlib import Path


def register(sub, common):
    p = sub.add_parser("scan", parents=[common], help="look at folders without adding anything (--census)")
    p.add_argument("roots", nargs="*", help="folders to look at (default: the configured paper folders)")
    p.add_argument("--census", action="store_true",
                   help="count PDFs by name (arXiv, ACL, personal), sizes, the fullest folders, .bib files "
                        "and LaTeX projects; opens no file")


def run(args, ctx):
    from ..config import load_config
    from ..errors import BSError, NotSetUp, UsageError
    from ..scan import census, load_rules

    if not args.census:
        raise UsageError("`scan` needs to be told what to do.", "Run `brutal-scholar scan --census [folders...]`.")
    try:
        paths = ctx.paths()
    except NotSetUp:
        paths = None          # setup runs the census before there is a data folder
    rules, roots = None, list(args.roots)
    if paths is not None:
        try:
            rules = load_rules(paths.rules)
        except BSError as exc:
            ctx.warn(f"{exc.message} The census ran without rules.")
        if not roots:
            roots = list(load_config(paths).paper_folders)
    if not roots:
        raise UsageError("No folders to look at.", "Pass folders: `brutal-scholar scan --census <folder> ...`.")
    report = census([Path(r).expanduser() for r in roots], rules)
    for rec in report["roots"]:
        if not rec["exists"]:
            ctx.warn(f"Not a folder: {rec['root']}")
    if report["capped"]:
        ctx.warn(report["note"])
    return report
