"""project new | list | show | set | link. WORKSTREAM F owns this file.

    project new <slug> --title T [--venue KEY:YEAR[:TRACK]] [--deadline D] [--team ID] [--folder P] [--stage S]
    project list                                  every project with its next deadline
    project show <slug>                           the record, its notes, linked entries, experiments, reviews, ideas
    project set <slug> [--stage S] [--deadline D|none] [--pin N|none] [--wait T] [--unwait T|N]
                       [--block T] [--unblock T|N]
    project link <slug> (--entry ID | --idea ID | --draft PATH | --folder PATH)

`--entry` adds the project to the entry's `projects` (as `entry set <id> project +slug`
does); the other three are recorded in the project. Dates are local YYYY-MM-DD.
"""
from ._stub import actions

STAGES = ("idea", "planning", "experiments", "writing", "submitted", "revision", "camera-ready", "done", "paused")


def register(sub, common):
    p = sub.add_parser("project", parents=[common], help="project records")
    s = actions(p)
    n = s.add_parser("new", parents=[common])
    n.add_argument("slug")
    n.add_argument("--title", required=True)
    n.add_argument("--venue", action="append", default=[], help="KEY:YEAR, repeatable")
    n.add_argument("--deadline", help="YYYY-MM-DD")
    n.add_argument("--team")
    n.add_argument("--folder", action="append", default=[])
    n.add_argument("--stage", choices=STAGES, default="planning")
    s.add_parser("list", parents=[common])
    sh = s.add_parser("show", parents=[common])
    sh.add_argument("slug")
    se = s.add_parser("set", parents=[common])
    se.add_argument("slug")
    se.add_argument("--stage", choices=STAGES)
    se.add_argument("--deadline")
    se.add_argument("--pin", help="a number, or none")
    for flag in ("--wait", "--unwait", "--block", "--unblock"):
        se.add_argument(flag, action="append", default=[])
    lk = s.add_parser("link", parents=[common])
    lk.add_argument("slug")
    g = lk.add_mutually_exclusive_group(required=True)
    g.add_argument("--entry")
    g.add_argument("--idea")
    g.add_argument("--draft")
    g.add_argument("--folder")


def _summary(p, watch, on, exps, reviews):
    from .. import projects
    nd = projects.next_deadline(p, watch, on)
    keys = {k for d in p["drafts"] for k in projects.draft_keys(d)}
    return {
        "slug": p["id"], "title": p["title"], "stage": p["stage"], "pin": p["pin"],
        "deadline": p["deadline"], "venues": p["venues"],
        "next_deadline": {**nd, "date": nd["date"].isoformat()} if nd else None,
        "waiting_on_me": len(p["waiting_on_me"]), "blockers": len(p["blockers"]),
        "experiments": sum(1 for e in exps if e["project"] == p["id"]),
        "drafts": len(p["drafts"]), "reviews": sum(r["reviews"] for k, r in reviews.items() if k in keys),
        "ideas": len(p["ideas"]), "updated": p["updated"],
    }


def run(args, ctx):
    from .. import experiments, projects
    paths = ctx.paths()
    action = args.action
    if action == "new":
        meta, notes = projects.create(paths, args.slug, title=args.title, venues=args.venue, deadline=args.deadline,
                                      team=args.team, folders=args.folder, stage=args.stage)
        for n in notes:
            ctx.warn(n)
        return {"project": projects.view(meta),
                "path": str(projects.project_file(paths, meta["id"])).replace("\\", "/")}

    if action == "list":
        on = projects.today()
        watch = projects.watch_list(paths, ctx.warn)
        exps = experiments.load_all(paths, warn=ctx.warn)
        reviews = projects.reviews(paths)
        rows = [_summary(p, watch, on, exps, reviews) for p in projects.load_all(paths, ctx.warn)]
        return {"today": on.isoformat(), "total": len(rows), "projects": rows}

    if action == "show":
        meta, body = projects.load(paths, args.slug)
        meta.pop("_extra", None)
        on = projects.today()
        watch = projects.watch_list(paths, ctx.warn)
        nd = projects.next_deadline(meta, watch, on)
        reviews = projects.reviews(paths)
        drafts = []
        for d in meta["drafts"]:
            found = next((reviews[k] for k in projects.draft_keys(d) if k in reviews), None)
            drafts.append({"draft": d, "review_key": projects.draft_keys(d)[0],
                           "reviews": found["reviews"] if found else 0,
                           "submissions": found["submissions"] if found else 0,
                           "latest_date": found["latest_date"] if found else None,
                           "latest_stage": found["latest_stage"] if found else None})
        states = {i["id"]: i["state"] for i in projects.ideas(paths)}
        entries = projects.entries_in(paths, meta["id"], ctx.warn)
        exps = [{"id": e["id"], "title": e["title"], "status": e["status"], "depends_on": e["depends_on"]}
                for e in experiments.load_all(paths, project=meta["id"], warn=ctx.warn)]
        return {"project": projects.view(meta, body=body),
                "path": str(projects.project_file(paths, meta["id"])).replace("\\", "/"),
                "next_deadline": {**nd, "date": nd["date"].isoformat()} if nd else None,
                "entries": {"total": len(entries), "items": entries[:50]},
                "experiments": exps, "drafts": drafts,
                "ideas": [{"id": i, "state": states.get(i, "missing")} for i in meta["ideas"]]}

    if action == "set":
        meta, changes = projects.update(paths, args.slug, stage=args.stage, deadline=args.deadline, pin=args.pin,
                                        wait=args.wait, unwait=args.unwait, block=args.block, unblock=args.unblock)
        return {"project": projects.view(meta), "changes": changes}

    # link
    meta, linked, notes = projects.link(paths, args.slug, entry=args.entry, idea=args.idea, draft=args.draft,
                                        folder=args.folder)
    for n in notes:
        ctx.warn(n)
    return {"project": projects.view(meta), "linked": linked}
