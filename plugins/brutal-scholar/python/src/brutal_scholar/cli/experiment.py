"""experiment add | list | show | set | schedule | ics. WORKSTREAM F owns this file.

    experiment add <project> --title T [--supports X ...] [--depends ID ...] [--gpu TYPE:COUNT] [--hours H]
                   [--memory-gb M] [--storage-gb S] [--start D] [--end D]
    experiment list [--project SLUG] | show <id>
    experiment set <id> [--status S] [--results PATH|none] [--start D|none] [--end D|none] [--depends ID ...|none]
    experiment schedule <project>      dependency order, dates back from the deadline, totals, problems (exit 0)
    experiment ics <project> [-o FILE]  the schedule as an RFC 5545 calendar file, all-day events, no network

Plans and tracks only: it never launches, stops or watches a run.
"""
from ._stub import actions

STATUSES = ("planned", "ready", "running", "done", "failed", "dropped")


def register(sub, common):
    p = sub.add_parser("experiment", parents=[common], help="experiments planned per project")
    s = actions(p)
    a = s.add_parser("add", parents=[common])
    a.add_argument("project")
    a.add_argument("--title", required=True)
    a.add_argument("--supports", action="append", default=[], help="a claim or hypothesis it supports")
    a.add_argument("--depends", action="append", default=[], help="an experiment id it needs first")
    a.add_argument("--gpu", help="TYPE:COUNT, e.g. A100:4")
    a.add_argument("--hours", type=float)
    a.add_argument("--memory-gb", type=float)
    a.add_argument("--storage-gb", type=float)
    a.add_argument("--start")
    a.add_argument("--end")
    ls = s.add_parser("list", parents=[common])
    ls.add_argument("--project")
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("id")
    se = s.add_parser("set", parents=[common])
    se.add_argument("id")
    se.add_argument("--status", choices=STATUSES)
    se.add_argument("--results")
    se.add_argument("--start")
    se.add_argument("--end")
    se.add_argument("--depends", action="append")
    sc = s.add_parser("schedule", parents=[common], help="order, dates back from the deadline, and problems")
    sc.add_argument("project")
    ic = s.add_parser("ics", parents=[common], help="the schedule as a calendar file")
    ic.add_argument("project")
    ic.add_argument("-o", "--out")


def run(args, ctx):
    from .. import experiments, projects
    paths = ctx.paths()
    action = args.action
    if action == "add":
        meta, notes = experiments.add(paths, args.project, title=args.title, supports=args.supports,
                                      depends=args.depends, gpu=args.gpu, hours=args.hours, memory_gb=args.memory_gb,
                                      storage_gb=args.storage_gb, start=args.start, end=args.end)
        for n in notes:
            ctx.warn(n)
        return {"experiment": experiments.view(meta),
                "path": str(experiments.exp_file(paths, meta["id"])).replace("\\", "/")}

    if action == "list":
        slug = projects.find_slug(paths, args.project) if args.project else None
        rows = experiments.load_all(paths, project=slug, warn=ctx.warn)
        return {"project": slug, "total": len(rows),
                "experiments": [{"id": e["id"], "project": e["project"], "title": e["title"], "status": e["status"],
                                 "status_source": e["status_source"], "depends_on": e["depends_on"],
                                 "gpu": f"{e['compute']['gpu_type']}:{e['compute']['gpu_count']}"
                                 if e["compute"]["gpu_type"] else None,
                                 "hours": e["compute"]["hours"], "start": e["start"], "end": e["end"]} for e in rows]}

    if action == "show":
        meta, body = experiments.load(paths, args.id, warn=ctx.warn)
        return {"experiment": experiments.view(meta, body),
                "path": str(experiments.exp_file(paths, meta["id"])).replace("\\", "/")}

    if action == "set":
        meta, changes, notes = experiments.update(paths, args.id, status=args.status, results=args.results,
                                                  start=args.start, end=args.end, depends=args.depends)
        for n in notes:
            ctx.warn(n)
        return {"experiment": experiments.view(meta), "changes": changes}

    if action == "schedule":
        return experiments.schedule(paths, args.project, warn=ctx.warn)

    # ics
    return experiments.write_ics(paths, args.project, args.out, warn=ctx.warn)
