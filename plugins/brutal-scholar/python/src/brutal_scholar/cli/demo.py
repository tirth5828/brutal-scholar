"""demo install <dir> [--no-fetch] [--source DIR]. WORKSTREAM G owns this file.

The demo folder is `<dir>`, never the configured data folder, so this works before
setup. The pointer to the researcher's own data folder changes only when they pass
`--data-dir` naming the same folder as `<dir>`.
"""
from ._stub import actions


def register(sub, common):
    p = sub.add_parser("demo", parents=[common], help="the demo data folder")
    s = actions(p)
    i = s.add_parser("install", parents=[common], help="build the demo data folder",
                     description="Build a demo data folder: two projects with experiments, a team, two seed ideas, "
                                 "a venue watch list and about 20 open-access papers fetched from arXiv. Safe to run "
                                 "again. Your own data folder is not touched; pass --data-dir with the same folder "
                                 "to point brutal-scholar at the demo.")
    i.add_argument("dir", help="where to put it (a new or empty folder, or an earlier demo)")
    i.add_argument("--no-fetch", action="store_true", help="records only; fetch the papers later")
    i.add_argument("--source", metavar="DIR",
                   help="the plugin's demo folder holding manifest.json (default: found from the plugin)")


def run(args, ctx):
    import os
    from pathlib import Path

    from .. import demo
    from ..errors import UsageError
    root = Path(args.dir).expanduser().resolve()
    given = getattr(args, "data_dir", None)
    switch = False
    if given:
        if os.path.normcase(str(Path(given).expanduser().resolve())) != os.path.normcase(str(root)):
            raise UsageError("--data-dir names a different folder from the demo's.",
                             "Leave --data-dir out to keep using your own data folder, or give the demo folder "
                             "for both to point brutal-scholar at the demo.")
        switch = True
    source = demo.find_source(args.source)
    return demo.install(root, source=source, fetch=not args.no_fetch, switch_pointer=switch,
                        progress=ctx.progress, warn=ctx.warn)
