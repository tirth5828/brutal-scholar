"""The research board. WORKSTREAM F owns this file.

One page across all projects, built on demand from the plain files and never
edited by hand (ADR 0005). It reads:

* project records (fields only; the notes body is never copied),
* experiments (title, status, dates, compute; never `supports`, notes or paths),
* `venues/watch.json` (public venue dates and links),
* idea front matter, `id` and `state` only (the body and every other idea file stay closed),
* review folders, by folder and file name only (no review file is opened).

Free text copied from a project record (title, waiting items, blockers) that
names an idea id is replaced by the id and the words "idea item", so idea
content cannot reach the hosted page through a side door.

Writes `board/board.json` (the data model) and `board/board.html` (one
self-contained file: inline CSS and JS, the JSON embedded, no external fetch).
"""
from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path

from . import experiments as xp
from . import projects
from .fsutil import read_json, write_text_atomic
from .paths import DataPaths

SCHEMA = 1
STAGE_WEIGHT = {"writing": 15, "experiments": 12, "revision": 12, "camera-ready": 12, "submitted": 5,
                "planning": 6, "idea": 3, "done": 0, "paused": 0}
PIPELINE = ("idea", "planning", "experiments", "writing", "submitted", "revision", "camera-ready", "done")
TABS = (("overview", "Overview"), ("projects", "Projects"), ("experiments", "Experiments"), ("deadlines", "Deadlines"))
KIND_LABEL = {"abstract": "abstract", "paper": "paper", "rebuttal": "rebuttal", "camera_ready": "camera-ready",
              "notification": "notification", "conference_start": "conference starts",
              "conference_end": "conference ends", "deadline": "project deadline"}
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTHS_LONG = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                "November", "December")


# -- the priority score (spec, Implementation Decisions) -------------------------------------
def proximity_points(days: int | None) -> int:
    if days is None:
        return 0
    return 40 if days <= 7 else 25 if days <= 30 else 10 if days <= 90 else 0


def _days_text(days: int) -> str:
    return "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"


def score(stage: str, nd: dict | None, blockers: int, waiting_items: int, ready: int) -> tuple[int, list[dict]]:
    """(score, reasons): deadline proximity + 10 per blocker + 8 per item waiting on the researcher + stage weight."""
    reasons = []
    if nd:
        pts = proximity_points(nd["days"])
        if pts:
            what = KIND_LABEL.get(nd["kind"], nd["kind"])
            where = f"{nd['venue']} {what}" if nd.get("venue") else what
            reasons.append({"key": "deadline", "points": pts,
                            "text": f"deadline {_days_text(nd['days'])} ({where}, {nd['date']})"})
    if blockers:
        reasons.append({"key": "blockers", "points": 10 * blockers,
                        "text": f"{blockers} blocker" + ("s" if blockers != 1 else "")})
    waiting = waiting_items + ready
    if waiting:
        parts = []
        if waiting_items:
            parts.append(f"{waiting_items} item" + ("s" if waiting_items != 1 else ""))
        if ready:
            parts.append(f"{ready} experiment" + ("s" if ready != 1 else "") + " ready to start")
        reasons.append({"key": "waiting", "points": 8 * waiting,
                        "text": f"{waiting} waiting on you (" + ", ".join(parts) + ")"})
    weight = STAGE_WEIGHT.get(stage, 0)
    if weight:
        reasons.append({"key": "stage", "points": weight, "text": f"stage {stage}"})
    return sum(r["points"] for r in reasons), reasons


def order_key(p: dict):
    """Pinned first in pin order, then by score, then by the next deadline, then by title."""
    nd = p["next_deadline"]["date"] if p["next_deadline"] else "9999-12-31"
    pinned = p["pin"] is not None
    return (0 if pinned else 1, p["pin"] if pinned else 0, -p["score"], nd, p["_sort_title"], p["slug"])


# -- every string on the board is built here from checked parts --------------------------------
def _id(value) -> str | None:
    text = str(value or "")
    return text if xp.ID.fullmatch(text) else None


def _day(value) -> str | None:
    return projects.iso(projects.day_or_none(value))


def _gpu(value) -> str | None:
    text = projects.guard(value, 24) if value else ""
    return text if xp.GPU_TYPE.fullmatch(text) else ("other" if text else None)


def problem(p: dict) -> dict:
    """A schedule problem for the board, rebuilt from its kind, checked ids, dates and GPU type.

    The schedule's own message is never copied: it could carry a string a hand edit put in a record.
    """
    ids = [i for i in (_id(x) for x in p.get("experiments") or []) if i]
    first = ids[0] if ids else "an experiment"
    dep = _id(p.get("dependency")) or "an unknown id"
    kind = p.get("kind")
    texts = {
        "no_deadline": "No deadline: dates cannot be computed.",
        "deadline_past": f"The deadline {_day(p.get('deadline')) or ''} has passed; every open experiment is late.",
        "cycle": " -> ".join(ids + ids[:1]) + " form a cycle; their dates cannot be computed.",
        "missing_dependency": f"{first} depends on {dep}, which does not exist.",
        "dropped_dependency": f"{first} depends on {dep}, which was dropped.",
        "external_dependency": f"{first} depends on {dep} from another project; it is not scheduled here.",
        "cannot_be_met": f"{first} had to start by {_day(p.get('latest_start'))} to finish before "
                         f"{_day(p.get('deadline'))}; it cannot be met.",
        "late_plan": f"{first} is planned to finish {_day(p.get('planned_end'))}, after its latest finish "
                     f"{_day(p.get('latest_finish'))}.",
        "gpu_overlap": f"{' and '.join(ids)} both need {_gpu(p.get('gpu_type')) or 'the same'} GPUs from "
                       f"{_day(p.get('start'))} to {_day(p.get('end'))}.",
    }
    kind = kind if kind in texts else "other"
    return {"kind": kind, "experiments": ids, "message": texts.get(kind, "A problem in the schedule.")}


def _hours_by_type(d: dict) -> dict:
    out: dict[str, float] = {}
    for k, v in (d or {}).items():
        key = _gpu(k) or "other"
        out[key] = round(out.get(key, 0) + float(v), 3)
    return {k: (int(v) if float(v).is_integer() else v) for k, v in out.items()}


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# -- the data model ----------------------------------------------------------------------------
def collect(paths: DataPaths, warn=None) -> dict:
    """Everything the board shows, as one JSON-ready dict. Idea ids and states only; no draft or review text."""
    said: set[str] = set()
    outer = warn

    def note(message: str) -> None:              # each warning once, though several readers meet the same record
        if message not in said:
            said.add(message)
            outer(message)

    warn = note if outer else None
    on = projects.today()
    watch = projects.watch_list(paths, warn)
    everything = xp.load_all(paths, warn=warn)
    reviews = projects.reviews(paths)
    ideas = projects.ideas(paths)
    state_of = {i["id"]: i["state"] for i in ideas}
    papers = projects.entry_counts(paths, warn)
    linked_ideas, linked_reviews = set(), set()

    rows, exp_rows = [], []
    for p in projects.load_all(paths, warn):
        slug = p["id"]
        nd = projects.next_deadline(p, watch, on)
        nd_out = {"date": nd["date"].isoformat(), "days": nd["days"], "kind": nd["kind"], "venue": nd["venue"],
                  "source": nd["source"]} if nd else None
        sched = xp.schedule(paths, slug, warn=warn, watch=watch, everything=everything)
        ready = sum(1 for e in sched["experiments"] if e["status"] == "ready")
        total, reasons = score(p["stage"], nd_out, len(p["blockers"]), len(p["waiting_on_me"]), ready)
        drafts = []
        for d in p["drafts"]:
            keys = projects.draft_keys(d)
            key = next((k for k in keys if k in reviews), keys[0])
            linked_reviews.add(key)
            r = reviews.get(key) or {}
            drafts.append({"key": projects.guard(key, 60), "reviews": r.get("reviews", 0),
                           "latest_date": r.get("latest_date"), "latest_stage": r.get("latest_stage"),
                           "stages_done": r.get("stages_done", 0), "submissions": r.get("submissions", 0)})
        idea_items = []
        for i in p["ideas"]:
            if projects.IDEA_ID.fullmatch(i):
                idea_items.append({"id": i, "state": state_of.get(i, "missing")})
                linked_ideas.add(i)
        by_state: dict[str, int] = {}
        for i in idea_items:
            by_state[i["state"]] = by_state.get(i["state"], 0) + 1
        for e in sched["experiments"]:
            if not _id(e["id"]):
                continue
            exp_rows.append({"project": slug, "id": e["id"], "title": projects.guard(e["title"], 120),
                             "status": e["status"] if e["status"] in xp.STATUSES else "planned",
                             "depends_on": [d for d in e["depends_on"] if _id(d)],
                             "duration_days": _num(e["duration_days"]), "gpu_type": _gpu(e["gpu_type"]),
                             "gpu_count": _num(e["gpu_count"]), "hours": _num(e["hours"]),
                             "gpu_hours": _num(e["gpu_hours"]), "storage_gb": _num(e["storage_gb"]),
                             "memory_gb": _num(e["memory_gb"]),
                             "planned_start": _day(e["planned_start"]), "planned_end": _day(e["planned_end"]),
                             "planned_from": e["planned_from"] if e["planned_from"] in ("record", "latest") else None,
                             "latest_start": _day(e["latest_start"]), "latest_finish": _day(e["latest_finish"]),
                             "slack_days": _num(e["slack_days"]),
                             "cannot_be_met": bool(e["cannot_be_met"]), "in_cycle": bool(e["in_cycle"])})
        rows.append({
            "slug": slug, "title": projects.guard(p["title"], 160), "_sort_title": p["title"].casefold(),
            "stage": p["stage"], "pin": p["pin"], "score": total, "reasons": reasons,
            "next_deadline": nd_out, "deadline": _day(p["deadline"]),
            "venues": [{"key": v["key"], "year": v["year"], "track": projects.guard(v["track"], 40) or None}
                       for v in p["venues"]],
            "team": p["team"] if p["team"] and projects.SLUG.fullmatch(p["team"]) else None,
            "waiting": [projects.guard(t) for t in p["waiting_on_me"]],
            "blockers": [projects.guard(t) for t in p["blockers"]],
            "waiting_count": len(p["waiting_on_me"]) + ready, "blocker_count": len(p["blockers"]),
            "ready_experiments": [e["id"] for e in sched["experiments"] if e["status"] == "ready"],
            "experiments": {"total": len(sched["experiments"]), "by_status": sched["totals"]["by_status"],
                            "problems": len(sched["problems"])},
            "schedule": {"deadline": _day(sched["deadline"]), "deadline_source": sched["deadline_source"],
                         "days_left": _num(sched["days_left"]), "order": [i for i in sched["order"] if _id(i)],
                         "problems": [problem(x) for x in sched["problems"]],
                         "totals": {"experiments": sched["totals"]["experiments"],
                                    "by_status": sched["totals"]["by_status"],
                                    "gpu_hours": _hours_by_type(sched["totals"]["gpu_hours"]),
                                    "gpu_hours_remaining": _hours_by_type(sched["totals"]["gpu_hours_remaining"]),
                                    "other_hours": _num(sched["totals"]["other_hours"]),
                                    "storage_gb": _num(sched["totals"]["storage_gb"]),
                                    "memory_gb_peak": _num(sched["totals"]["memory_gb_peak"])}},
            "reviews": {"total": sum(d["reviews"] for d in drafts), "drafts": drafts,
                        "submissions": sum(d["submissions"] for d in drafts)},
            "ideas": {"items": idea_items, "by_state": by_state},
            "papers": papers.get(slug.casefold(), 0),
            "updated": _day(p["updated"]),
        })
    rows.sort(key=order_key)
    for n, r in enumerate(rows, 1):
        r["rank"] = n
        r.pop("_sort_title", None)

    slugs_for = {}
    for r in rows:
        for v in r["venues"]:
            slugs_for.setdefault((v["key"], v["year"]), []).append(r["slug"])
            slugs_for.setdefault((v["key"], None), []).append(r["slug"])
    deadlines = []
    for w in watch:
        tied = sorted(set(slugs_for.get((w["key"], w["year"]), []) + slugs_for.get((w["key"], None), [])))
        for kind, d in w["dates"].items():
            deadlines.append({"date": d.isoformat(), "days": (d - on).days, "kind": kind,
                              "label": KIND_LABEL.get(kind, kind), "deadline": kind in projects.DEADLINE_KINDS,
                              "key": w["key"], "year": w["year"], "title": w["title"], "link": w["link"],
                              "sources": w["sources"], "projects": tied})
    deadlines.sort(key=lambda d: (d["date"], d["key"], projects.WATCH_KINDS.index(d["kind"])))

    idea_states: dict[str, int] = {}
    for i in ideas:
        idea_states[i["state"]] = idea_states.get(i["state"], 0) + 1
    upcoming = [r["next_deadline"] for r in rows if r["next_deadline"]]
    nearest = min(upcoming, key=lambda d: d["date"]) if upcoming else None
    by_status = {s: 0 for s in xp.STATUSES}
    for e in exp_rows:
        by_status[e["status"]] += 1
    return {
        "schema": SCHEMA, "today": on.isoformat(), "empty": not rows,
        "counts": {"projects": len(rows), "pinned": sum(1 for r in rows if r["pin"] is not None),
                   "waiting": sum(r["waiting_count"] for r in rows), "blockers": sum(r["blocker_count"] for r in rows),
                   "experiments": len(exp_rows), "experiments_by_status": by_status,
                   "problems": sum(len(r["schedule"]["problems"]) for r in rows),
                   "ideas": len(ideas), "reviews": sum(r["reviews"] for r in reviews.values()),
                   "submissions": sum(r["submissions"] for r in reviews.values()),
                   "deadlines_upcoming": sum(1 for d in deadlines if d["days"] >= 0 and d["deadline"])},
        "next_deadline": ({**nearest, "project": next(r["slug"] for r in rows if r["next_deadline"] == nearest)}
                          if nearest else None),
        "projects": rows,
        "experiments": exp_rows,
        "deadlines": deadlines,
        "ideas": {"total": len(ideas), "by_state": idea_states,
                  "unlinked": sum(1 for i in ideas if i["id"] not in linked_ideas)},
        "reviews": {"total": sum(r["reviews"] for r in reviews.values()), "drafts": len(reviews),
                    "unlinked": sum(1 for k in reviews if k not in linked_reviews)},
    }


# -- writing ----------------------------------------------------------------------------------
def build(paths: DataPaths, out: str | None = None, warn=None) -> dict:
    """Write board.json and board.html (and copies under `out`); return the order with reasons, paths and counts."""
    from . import __version__
    model = collect(paths, warn)
    model["generator"] = f"brutal-scholar {__version__}"
    page = render(model)
    data = json.dumps(model, indent=2, ensure_ascii=False) + "\n"
    folder = paths.board
    targets = [folder]
    if out:
        extra = Path(projects.check_local_path(out, "--out")).expanduser()
        if extra.resolve() != folder.resolve():
            targets.append(extra)
    written = []
    for t in targets:
        write_text_atomic(t / "board.json", data)
        write_text_atomic(t / "board.html", page)
        written.append({"json": _shown(t / "board.json"), "html": _shown(t / "board.html")})
    artifact = read_json(folder / "artifact.json", default=None)
    return {
        "json": written[0]["json"], "html": written[0]["html"], "copies": written[1:],
        "empty": model["empty"], "today": model["today"],
        "order": [{"rank": r["rank"], "slug": r["slug"], "title": r["title"], "pin": r["pin"], "score": r["score"],
                   "stage": r["stage"], "next_deadline": r["next_deadline"],
                   "reasons": (["pinned " + str(r["pin"])] if r["pin"] is not None else [])
                   + [f"{x['text']}: +{x['points']}" for x in r["reasons"]]} for r in model["projects"]],
        "counts": model["counts"],
        "artifact": artifact if isinstance(artifact, dict) else None,
        "bytes": len(page.encode("utf-8")),
    }


def _shown(p: Path) -> str:
    return str(p.resolve()).replace("\\", "/")


# -- the page -----------------------------------------------------------------------------------
def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _d(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def fmt_day(text: str | None, year: bool = True) -> str:
    d = _d(text)
    if not d:
        return ""
    return f"{_DAYS[d.weekday()]} {d.day} {_MONTHS[d.month - 1]}" + (f" {d.year}" if year else "")


def fmt_short(text: str | None) -> str:
    d = _d(text)
    return f"{d.day} {_MONTHS[d.month - 1]}" if d else ""


def urgency(days: int | None) -> str:
    if days is None:
        return "none"
    if days < 0:
        return "past"
    return "hot" if days <= 7 else "warm" if days <= 30 else "calm" if days <= 90 else "far"


def days_label(days: int | None) -> str:
    if days is None:
        return "no date"
    if days < 0:
        return f"{-days} day{'s' if days != -1 else ''} ago"
    return _days_text(days)


def fmt_num(n) -> str:
    if n is None:
        return ""
    n = float(n)
    return str(int(n)) if n.is_integer() else f"{n:.1f}"


def fmt_gb(n) -> str:
    if not n:
        return "0 GB"
    return f"{fmt_num(n / 1000)} TB" if n >= 1000 else f"{fmt_num(n)} GB"


def _venue(v: dict) -> str:
    text = v["key"].upper() + (f" {v['year']}" if v.get("year") else "")
    return text + (f" · {v['track']}" if v.get("track") else "")


def _status_bar(by_status: dict, total: int) -> str:
    if not total:
        return '<span class="bar bar-empty" aria-hidden="true"></span>'
    segs = "".join(f'<span class="seg s-{s}" style="flex:{n}"></span>'
                   for s, n in by_status.items() if n)
    return f'<span class="bar" aria-hidden="true">{segs}</span>'


def _status_words(by_status: dict) -> str:
    return " · ".join(f"{n} {s}" for s, n in by_status.items() if n) or "none"


def _stage_track(stage: str) -> str:
    if stage == "paused":
        return ('<div class="track paused" role="img" aria-label="Stage: paused">'
                + "".join('<span></span>' for _ in PIPELINE) + "</div>")
    at = PIPELINE.index(stage) if stage in PIPELINE else 0
    cells = "".join(f'<span class="{"on" if k < at else "now" if k == at else ""}" title="{esc(s)}"></span>'
                    for k, s in enumerate(PIPELINE))
    return f'<div class="track" role="img" aria-label="Stage {at + 1} of {len(PIPELINE)}: {esc(stage)}">{cells}</div>'


def _reasons(p: dict) -> str:
    items = "".join(f'<li><b>+{r["points"]}</b> {esc(r["text"])}</li>' for r in p["reasons"])
    if not items:
        items = '<li class="quiet">no deadline, blockers or waiting items</li>'
    return f'<ul class="reasons" aria-label="Why it ranks here">{items}</ul>'


def _due(nd: dict | None) -> str:
    if not nd:
        return '<div class="due u-none"><span class="due-n">—</span><span class="due-l">no deadline set</span></div>'
    u = urgency(nd["days"])
    what = KIND_LABEL.get(nd["kind"], nd["kind"])
    where = f"{nd['venue'].upper()} {what}" if nd.get("venue") else what
    n = "today" if nd["days"] == 0 else str(nd["days"])
    unit = "" if nd["days"] == 0 else ("day" if nd["days"] == 1 else "days")
    return (f'<div class="due u-{u}"><span class="due-n">{esc(n)}</span><span class="due-u">{unit}</span>'
            f'<span class="due-l">{esc(where)} · {esc(fmt_day(nd["date"]))}</span></div>')


def _card(p: dict) -> str:
    u = urgency(p["next_deadline"]["days"]) if p["next_deadline"] else "none"
    chips = [f'<span class="stage st-{esc(p["stage"])}">{esc(p["stage"])}</span>']
    if p["pin"] is not None:
        chips.append(f'<span class="pin">pinned {esc(p["pin"])}</span>')
    chips += [f'<span class="venue">{esc(_venue(v))}</span>' for v in p["venues"]]
    ex = p["experiments"]
    rv = p["reviews"]
    latest = max((d for d in rv["drafts"] if d["latest_date"]), key=lambda d: d["latest_date"], default=None)
    idea_text = " · ".join(f"{n} {s}" for s, n in sorted(p["ideas"]["by_state"].items())) or "none"
    facts = [
        ("Waiting on you", f'<strong class="{"n-alert" if p["waiting_count"] else ""}">{p["waiting_count"]}</strong>'),
        ("Blockers", f'<strong class="{"n-hot" if p["blocker_count"] else ""}">{p["blocker_count"]}</strong>'),
        ("Experiments", f'{_status_bar(ex["by_status"], ex["total"])}<span class="fx">{esc(_status_words(ex["by_status"]))}'
                        + (f' · <em class="warn">{ex["problems"]} problem{"s" if ex["problems"] != 1 else ""}</em>'
                           if ex["problems"] else "") + "</span>"),
        ("Reviews", f'<strong>{rv["total"]}</strong><span class="fx">'
                    + (esc(f'latest: {latest["latest_stage"] or "started"}, {fmt_short(latest["latest_date"])}')
                       if latest else "none yet") + "</span>"),
        ("Ideas", f'<span class="fx">{esc(idea_text)}</span>'),
    ]
    facts_html = "".join(f"<div><dt>{esc(k)}</dt><dd>{v}</dd></div>" for k, v in facts)
    dimmed = " dim" if p["stage"] in ("done", "paused") else ""
    return (f'<li class="card u-{u}{dimmed}" id="o-{esc(p["slug"])}">'
            f'<div class="rank" aria-hidden="true">{p["rank"]:02d}</div>'
            f'<div class="card-main"><div class="card-head"><div>'
            f'<h3 class="ptitle"><a href="#p-{esc(p["slug"])}" data-tab="projects">{esc(p["title"])}</a></h3>'
            f'<div class="chips">{"".join(chips)}</div></div>{_due(p["next_deadline"])}</div>'
            f'{_stage_track(p["stage"])}'
            f'<div class="why">{_reasons(p)}<span class="score" title="priority score">score <b>{p["score"]}</b></span></div>'
            f'<dl class="facts">{facts_html}</dl></div></li>')


def _empty_overview() -> str:
    return ('<div class="empty"><h2>Nothing on the board yet</h2>'
            '<p>The board shows every project you are running, ranked by what needs you first: deadlines, '
            'blockers, things waiting on you and the stage each project is in.</p>'
            '<ol><li>Start a project: <code>brutal-scholar project new my-paper --title "My paper" '
            '--venue iclr:2027 --deadline 2027-01-29</code>, or ask Claude to set one up with the '
            '<code>brutal-scholar:project</code> skill.</li>'
            '<li>Add what is waiting on you: <code>brutal-scholar project set my-paper --wait "reply to co-author"</code>.</li>'
            '<li>Rebuild the board: <code>brutal-scholar board build</code>.</li></ol></div>')


def _overview(m: dict) -> str:
    if m["empty"]:
        return _empty_overview()
    cards = "".join(_card(p) for p in m["projects"])
    loose = []
    if m["ideas"]["unlinked"]:
        loose.append(f'{m["ideas"]["unlinked"]} idea{"s" if m["ideas"]["unlinked"] != 1 else ""} not tied to a project')
    if m["reviews"]["unlinked"]:
        loose.append(f'{m["reviews"]["unlinked"]} reviewed draft{"s" if m["reviews"]["unlinked"] != 1 else ""} '
                     'not tied to a project')
    note = f'<p class="aside">{esc("; ".join(loose))}.</p>' if loose else ""
    return (f'<div class="section-head"><h2>Priorities</h2><p>Pinned projects first, then by score: deadline '
            f'proximity, 10 per blocker, 8 per item waiting on you, and the stage.</p></div>'
            f'<ol class="cards">{cards}</ol>{note}')


def _list(items: list[str], empty: str) -> str:
    if not items:
        return f'<p class="quiet">{esc(empty)}</p>'
    return "<ul class=\"plain\">" + "".join(f"<li>{esc(i)}</li>" for i in items) + "</ul>"


def _review_track(done: int) -> str:
    cells = "".join(f'<span class="{"on" if k < done else ""}" title="{esc(s)}"></span>'
                    for k, s in enumerate(projects.REVIEW_STAGES))
    return f'<span class="track mini" role="img" aria-label="{done} of {len(projects.REVIEW_STAGES)} stages">{cells}</span>'


def _project_section(p: dict, exps: list[dict], deadlines: list[dict]) -> str:
    head = (f'<header class="phead"><span class="rank-sm">{p["rank"]:02d}</span><div><h3>{esc(p["title"])}</h3>'
            f'<div class="chips"><span class="stage st-{esc(p["stage"])}">{esc(p["stage"])}</span>'
            + (f'<span class="pin">pinned {esc(p["pin"])}</span>' if p["pin"] is not None else "")
            + "".join(f'<span class="venue">{esc(_venue(v))}</span>' for v in p["venues"])
            + (f'<span class="venue">team {esc(p["team"])}</span>' if p["team"] else "")
            + f'<span class="slug">{esc(p["slug"])}</span></div></div>'
            f'<div class="pscore">score <b>{p["score"]}</b></div></header>')
    dl_rows = []
    if p["deadline"]:
        d = (_d(p["deadline"]) - _d(p["_today"])).days
        dl_rows.append((p["deadline"], "project deadline", d))
    for d in deadlines:
        if p["slug"] in d["projects"] and d["days"] >= 0 and d["deadline"]:
            dl_rows.append((d["date"], f'{d["key"].upper()} {d["year"] or ""} {d["label"]}'.replace("  ", " "), d["days"]))
    dl_rows.sort()
    dl_html = ("<ul class=\"dates\">" + "".join(
        f'<li class="u-{urgency(n)}"><span class="d">{esc(fmt_day(day, year=False))}</span>'
        f'<span class="left">{esc(days_label(n))}</span><span class="what">{esc(what)}</span></li>'
        for day, what, n in dl_rows[:5]) + "</ul>"
        if dl_rows else '<p class="quiet">No upcoming dates. Set one with <code>project set --deadline</code>.</p>')
    waiting = list(p["waiting"]) + [f"{i} is ready to start" for i in p["ready_experiments"]]
    ex_rows = [e for e in exps if e["project"] == p["slug"]]
    ex_html = ('<table class="tbl"><thead><tr><th scope="col">Experiment</th><th scope="col">Status</th>'
               '<th scope="col">Planned</th><th scope="col">Compute</th></tr></thead><tbody>' + "".join(
                   f'<tr><td><span class="id">{esc(e["id"])}</span> {esc(e["title"])}</td>'
                   f'<td><span class="status s-{esc(e["status"])}">{esc(e["status"])}</span></td>'
                   f'<td class="nowrap">{esc(_planned(e))}</td><td>{esc(_compute(e))}</td></tr>' for e in ex_rows)
               + "</tbody></table>") if ex_rows else '<p class="quiet">No experiments planned.</p>'
    rv = p["reviews"]["drafts"]
    rv_html = ('<ul class="drafts">' + "".join(
        f'<li><span class="id">{esc(d["key"])}</span><span class="dr-stage">{_review_track(d["stages_done"])}'
        f'{esc(d["latest_stage"] or "not reviewed")}</span><span class="quiet">'
        + esc(f'{d["reviews"]} review{"s" if d["reviews"] != 1 else ""}'
              + (f', latest {fmt_short(d["latest_date"])}' if d["latest_date"] else "")
              + (f' · {d["submissions"]} submission package{"s" if d["submissions"] != 1 else ""}'
                 if d["submissions"] else "")) + "</span></li>" for d in rv)
        + "</ul>") if rv else '<p class="quiet">No drafts linked.</p>'
    ideas = p["ideas"]["items"]
    idea_html = ('<ul class="tags">' + "".join(
        f'<li><span class="id">{esc(i["id"])}</span> {esc(i["state"])}</li>' for i in ideas) + "</ul>"
        if ideas else '<p class="quiet">No ideas linked.</p>')
    lib_html = (f'<p class="lib"><strong class="big">{p["papers"]}</strong> '
                f'paper{"s" if p["papers"] != 1 else ""} from the library linked</p>')
    panels = [
        ("Next dates", dl_html, ""),
        ("Waiting on you", _list(waiting, "Nothing is waiting on you."), ""),
        ("Blockers", _list(p["blockers"], "No blockers."), " hot" if p["blockers"] else ""),
        ("Why it ranks here", _reasons(p), ""),
        ("Experiments", ex_html, " wide"),
        ("Drafts and reviews", rv_html, ""),
        ("Ideas and library", idea_html + lib_html, ""),
    ]
    body = "".join(f'<div class="panel{cls}"><h4>{esc(t)}</h4>{h}</div>' for t, h, cls in panels)
    return f'<section class="project" id="p-{esc(p["slug"])}" aria-label="{esc(p["title"])}">{head}<div class="pgrid">{body}</div></section>'


def _planned(e: dict) -> str:
    if not e["planned_start"]:
        return "in a cycle" if e["in_cycle"] else "no dates"
    span = fmt_short(e["planned_start"]) + ("" if e["planned_start"] == e["planned_end"] else f" – {fmt_short(e['planned_end'])}")
    return span + (" (latest)" if e["planned_from"] == "latest" else "")


def _compute(e: dict) -> str:
    parts = []
    if e["gpu_type"]:
        parts.append(f'{e["gpu_count"] or 1}× {e["gpu_type"]}')
    if e["hours"]:
        parts.append(f'{fmt_num(e["hours"])} h')
    if e["storage_gb"]:
        parts.append(fmt_gb(e["storage_gb"]))
    return " · ".join(parts) or "—"


def _projects(m: dict) -> str:
    if m["empty"]:
        return _empty_overview()
    jump = "".join(f'<li><a href="#p-{esc(p["slug"])}"><span class="id">{p["rank"]:02d}</span> {esc(p["title"])}</a></li>'
                   for p in m["projects"])
    secs = "".join(_project_section({**p, "_today": m["today"]}, m["experiments"], m["deadlines"]) for p in m["projects"])
    return f'<nav class="jump" aria-label="Projects"><ul>{jump}</ul></nav>{secs}'


# -- experiments: the dependency graph and the timeline -----------------------------------------
def _layers(rows: list[dict]) -> dict[str, int]:
    ids = [r["id"] for r in rows]
    known = set(ids)
    parents = {r["id"]: [d for d in r["depends_on"] if d in known and d != r["id"]] for r in rows}
    layer: dict[str, int] = {}
    remaining = set(ids)
    for _ in range(len(ids) + 1):
        ready = [i for i in sorted(remaining) if all(p in layer for p in parents[i])]
        if not ready:
            break
        for i in ready:
            layer[i] = 1 + max([layer[p] for p in parents[i]] or [-1])
            remaining.discard(i)
    top = max(layer.values(), default=-1) + 1
    for i in sorted(remaining):                     # in or after a cycle: one column at the end
        layer[i] = top
    return layer


def _dag(rows: list[dict]) -> str:
    if not rows:
        return ""
    layer = _layers(rows)
    cols: dict[int, list[str]] = {}
    for r in rows:
        cols.setdefault(layer[r["id"]], []).append(r["id"])
    W, H, GX, GY, PAD = 188, 48, 56, 14, 8
    pos = {}
    for c, ids in cols.items():
        for k, i in enumerate(sorted(ids)):
            pos[i] = (PAD + c * (W + GX), PAD + k * (H + GY))
    width = PAD * 2 + (max(cols) + 1) * W + max(cols) * GX
    height = PAD * 2 + max(len(v) for v in cols.values()) * (H + GY) - GY
    by = {r["id"]: r for r in rows}
    if not any(d in pos and d != r["id"] or d == r["id"] for r in rows for d in r["depends_on"]):
        return '<p class="quiet">No dependencies between these experiments: each can run on its own.</p>'
    edges, loops = [], False
    for r in rows:
        for d in r["depends_on"]:
            if d not in pos:
                continue
            (x1, y1), (x2, y2) = pos[d], pos[r["id"]]
            bad = by[d]["in_cycle"] and r["in_cycle"]
            if x2 > x1:
                sx, sy, ex, ey = x1 + W, y1 + H / 2, x2, y2 + H / 2
                mid = (sx + ex) / 2
                path = f"M{sx:.0f},{sy:.0f} C{mid:.0f},{sy:.0f} {mid:.0f},{ey:.0f} {ex - 2:.0f},{ey:.0f}"
            else:                                   # same column or backward: loop around below
                loops = True
                sx, sy, ex, ey = x1 + W / 2, y1 + H, x2 + W / 2, y2 + H
                dip = max(sy, ey) + GY + 6
                path = f"M{sx:.0f},{sy:.0f} C{sx:.0f},{dip:.0f} {ex:.0f},{dip:.0f} {ex:.0f},{ey + 2:.0f}"
            edges.append(f'<path class="edge{" bad" if bad else ""}" d="{path}" marker-end="url(#arr{"-bad" if bad else ""})"/>')
    nodes = []
    for r in rows:
        x, y = pos[r["id"]]
        title = r["title"] if len(r["title"]) <= 24 else r["title"][:23].rstrip() + "…"
        cls = f"node s-{r['status']}" + (" cyc" if r["in_cycle"] else "") + (" late" if r["cannot_be_met"] else "")
        nodes.append(f'<g class="{cls}" transform="translate({x},{y})"><title>{esc(r["id"] + ": " + r["title"] + " (" + r["status"] + ")")}</title>'
                     f'<rect width="{W}" height="{H}" rx="7"/><rect class="band" width="5" height="{H}" rx="2"/>'
                     f'<text x="14" y="19" class="nid">{esc(r["id"])} · {esc(r["status"])}</text>'
                     f'<text x="14" y="36" class="nt">{esc(title)}</text></g>')
    height += (GY + 10) if loops else 0
    desc = "; ".join(f'{r["id"]} after {", ".join(r["depends_on"])}' for r in rows if r["depends_on"]) or "no dependencies"
    return (f'<div class="dag-wrap"><svg class="dag" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'role="img" aria-label="Dependency graph: {esc(desc)}">'
            '<defs><marker id="arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M0,0 L8,4 L0,8 z" class="arrow"/></marker>'
            '<marker id="arr-bad" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            '<path d="M0,0 L8,4 L0,8 z" class="arrow bad"/></marker></defs>'
            + "".join(edges) + "".join(nodes) + "</svg></div>")


def _timeline(rows: list[dict], sched: dict, today: str) -> str:
    dated = [r for r in rows if r["planned_start"]]
    if not dated:
        why = "Set a deadline to see the timeline." if not sched["deadline"] else "No experiment has dates yet."
        return f'<p class="quiet">{esc(why)}</p>'
    t0 = _d(today)
    starts = [_d(r["planned_start"]) for r in dated] + [t0]
    ends = [_d(r["planned_end"]) for r in dated] + [t0]
    if sched["deadline"]:
        ends.append(_d(sched["deadline"]))
    lo, hi = min(starts), max(ends) + timedelta(days=1)
    span = max(1, (hi - lo).days)

    def pct(d: date) -> float:
        return round(100 * (d - lo).days / span, 3)

    ticks = []
    step_month = span > 50
    d = date(lo.year, lo.month, 1) if step_month else lo - timedelta(days=lo.weekday())
    while d < hi:
        if d >= lo:
            label = (_MONTHS[d.month - 1] + (f" {d.year}" if d.month == 1 else "")) if step_month else fmt_short(d.isoformat())
            minor = " minor" if len(ticks) % 2 else ""
            ticks.append(f'<span class="tick{minor}" style="left:{pct(d)}%">{esc(label)}</span>')
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1) if step_month else d + timedelta(days=7)
    marks = f'<span class="mark mk-today" style="left:{pct(t0)}%" title="today"></span>'
    if sched["deadline"]:
        marks += f'<span class="mark mk-dl" style="left:{pct(_d(sched["deadline"]))}%" title="deadline"></span>'
    lines = []
    for r in rows:
        label = f'<div class="tl-label"><span class="id">{esc(r["id"])}</span> {esc(r["title"])}</div>'
        if r["planned_start"]:
            a, b = _d(r["planned_start"]), _d(r["planned_end"]) + timedelta(days=1)
            cls = f"tl-bar s-{r['status']}" + (" latest" if r["planned_from"] == "latest" else "") \
                + (" late" if r["cannot_be_met"] else "")
            tip = f'{r["id"]}: {fmt_short(r["planned_start"])} – {fmt_short(r["planned_end"])}'
            if r["latest_start"]:
                tip += f'; start by {fmt_short(r["latest_start"])}'
            bar = (f'<span class="{cls}" style="left:{pct(a)}%;width:{max(0.6, pct(b) - pct(a))}%" '
                   f'title="{esc(tip)}"></span>')
            when = f'<span class="tl-when">{esc(_planned(r))}</span>'
        else:
            bar, when = "", f'<span class="tl-when quiet">{esc(_planned(r))}</span>'
        lines.append(f'<div class="tl-row">{label}<div class="tl-track">{bar}</div>{when}</div>')
    legend = ('<div class="legend"><span><i class="lg lg-solid"></i>dates in the record</span>'
              '<span><i class="lg lg-latest"></i>latest window, back from the deadline</span>'
              '<span><i class="lg lg-late"></i>cannot be met</span>'
              '<span><i class="lg lg-today"></i>today</span><span><i class="lg lg-dl"></i>deadline</span>'
              '<span>bar colour: status</span></div>')
    return (f'<div class="tl"><div class="tl-row tl-axis"><div class="tl-label"></div><div class="tl-track">{"".join(ticks)}'
            f'</div><span class="tl-when"></span></div>{"".join(lines)}<div class="tl-marks"><div class="tl-label"></div>'
            f'<div class="tl-track">{marks}</div><span class="tl-when"></span></div></div>{legend}')


def _experiments(m: dict) -> str:
    if not m["experiments"]:
        return ('<div class="empty"><h2>No experiments planned yet</h2><p>Plan the evidence each claim needs, with '
                'its dependencies and compute, and the board shows the order, the dates back from the deadline and '
                'anything that cannot be met.</p><ol><li>Add one: <code>brutal-scholar experiment add my-paper '
                '--title "Baseline on dataset A" --gpu A100:4 --hours 30</code>, or ask Claude with the '
                '<code>brutal-scholar:experiment-plan</code> skill.</li><li>See the schedule: '
                '<code>brutal-scholar experiment schedule my-paper</code>.</li></ol></div>')
    out = []
    totals_all: dict[str, float] = {}
    for p in m["projects"]:
        rows = [e for e in m["experiments"] if e["project"] == p["slug"]]
        if not rows:
            continue
        s = p["schedule"]
        for k, v in s["totals"]["gpu_hours"].items():
            totals_all[k] = totals_all.get(k, 0) + v
        dl = (f'deadline {esc(fmt_day(s["deadline"]))} · {esc(days_label(s["days_left"]))}'
              + (f' <span class="quiet">({esc(s["deadline_source"])})</span>' if s["deadline_source"] not in (None, "project") else "")
              if s["deadline"] else "no deadline")
        probs = s["problems"]
        prob_html = ('<ul class="problems" aria-label="Problems">' + "".join(
            f'<li class="pk-{esc(x["kind"])}"><span class="pk">{esc(x["kind"].replace("_", " "))}</span> {esc(x["message"])}</li>'
            for x in probs) + "</ul>") if probs else '<p class="ok-line">No problems: the plan fits before the deadline.</p>'
        t = s["totals"]
        gpu = " · ".join(f"{esc(k)} {fmt_num(v)} GPU-h" for k, v in t["gpu_hours"].items()) or "no GPU time"
        left = " · ".join(f"{esc(k)} {fmt_num(v)}" for k, v in t["gpu_hours_remaining"].items())
        stats = (f'<dl class="stats"><div><dt>Experiments</dt><dd>{t["experiments"]}<span class="fx">{esc(_status_words(t["by_status"]))}</span></dd></div>'
                 f'<div><dt>GPU time</dt><dd>{gpu}' + (f'<span class="fx">left: {left}</span>' if left else "") + "</dd></div>"
                 + (f'<div><dt>Storage</dt><dd>{esc(fmt_gb(t["storage_gb"]))}</dd></div>' if t["storage_gb"] else "")
                 + (f'<div><dt>Peak memory</dt><dd>{esc(fmt_num(t["memory_gb_peak"]))} GB</dd></div>' if t["memory_gb_peak"] else "")
                 + "</dl>")
        out.append(f'<section class="xp" id="x-{esc(p["slug"])}"><header class="xhead"><h3>{esc(p["title"])}</h3>'
                   f'<p class="quiet">{dl}</p></header>{stats}{prob_html}'
                   f'<h4>Dependencies</h4>{_dag(rows)}<h4>Timeline</h4>{_timeline(rows, s, m["today"])}</section>')
    return "".join(out)


def _deadlines(m: dict) -> str:
    if not m["deadlines"]:
        return ('<div class="empty"><h2>No venues on the watch list</h2><p>Watch a venue and its dates appear here '
                'in order, with the links they came from, and count toward each project\'s priority.</p>'
                '<ol><li>Watch one: <code>brutal-scholar venue watch add iclr --year 2027</code>, or ask Claude with '
                'the <code>brutal-scholar:deadline-watch</code> skill.</li><li>Tie it to a project with '
                '<code>--venue iclr:2027</code> when you create the project.</li></ol></div>')
    upcoming = [d for d in m["deadlines"] if d["days"] >= 0]
    past = [d for d in m["deadlines"] if d["days"] < 0]

    def row(d: dict) -> str:
        links = []
        if d["link"]:
            links.append(f'<a href="{esc(d["link"])}" rel="noopener noreferrer" target="_blank">venue page</a>')
        for k, s in enumerate(d["sources"], 1):
            links.append(f'<a href="{esc(s)}" rel="noopener noreferrer" target="_blank">source {k}</a>')
        tied = "".join(f'<a class="ptag" href="#p-{esc(s)}" data-tab="projects">{esc(s)}</a>' for s in d["projects"])
        dd = _d(d["date"])
        u = urgency(d["days"]) if d["deadline"] else "event"
        return (f'<li class="dl u-{u}"><div class="dl-date"><span class="dow">{_DAYS[dd.weekday()]}</span>'
                f'<span class="dom">{dd.day}</span></div><div class="dl-main"><div class="dl-what">'
                f'<strong>{esc(d["key"].upper())} {esc(d["year"] or "")}</strong> <span class="kind k-{esc(d["kind"])}">{esc(d["label"])}</span>'
                f'{tied}</div><div class="dl-title">{esc(d["title"] or "")}</div>'
                f'<div class="dl-links">{" · ".join(links) or "<span class=quiet>no source link recorded</span>"}</div></div>'
                f'<div class="dl-left">{esc(days_label(d["days"]))}</div></li>')

    def grouped(items: list[dict]) -> str:
        out, current = [], None
        for d in items:
            dd = _d(d["date"])
            key = (dd.year, dd.month)
            if key != current:
                if current:
                    out.append("</ol>")
                out.append(f'<h3 class="month">{_MONTHS_LONG[dd.month - 1]} {dd.year}</h3><ol class="dls">')
                current = key
            out.append(row(d))
        if current:
            out.append("</ol>")
        return "".join(out)

    html_up = grouped(upcoming) if upcoming else '<p class="quiet">No upcoming dates on the watch list.</p>'
    html_past = (f'<details class="past"><summary>{len(past)} date{"s" if len(past) != 1 else ""} already passed</summary>'
                 f'{grouped(list(reversed(past)))}</details>') if past else ""
    return (f'<div class="section-head"><h2>Venue dates</h2><p>From the watch list. Dates change: '
            f'check the venue page before you plan around one.</p></div>{html_up}{html_past}')


def _in_projects(n: int) -> str:
    return "in no project" if not n else f"in {n} project" + ("s" if n != 1 else "")


def _metrics(m: dict) -> str:
    c = m["counts"]
    nd = m["next_deadline"]
    if nd:
        what = KIND_LABEL.get(nd["kind"], nd["kind"])
        where = f'{nd["venue"].upper()} {what}' if nd.get("venue") else what
        first = (f'<div class="metric u-{urgency(nd["days"])}"><dt>Next deadline</dt><dd>{esc(days_label(nd["days"]))}'
                 f'<span>{esc(where)} · {esc(fmt_short(nd["date"]))}</span></dd></div>')
    else:
        first = '<div class="metric"><dt>Next deadline</dt><dd>—<span>none set</span></dd></div>'
    xs = c["experiments_by_status"]
    wp = sum(1 for p in m["projects"] if p["waiting_count"])
    bp = sum(1 for p in m["projects"] if p["blocker_count"])
    return (f'<dl class="metrics">{first}'
            f'<div class="metric"><dt>Waiting on you</dt><dd>{c["waiting"]}<span>{_in_projects(wp)}</span></dd></div>'
            f'<div class="metric{" u-hot" if c["blockers"] else ""}"><dt>Blockers</dt><dd>{c["blockers"]}<span>{_in_projects(bp)}</span></dd></div>'
            f'<div class="metric{" u-warm" if c["problems"] else ""}"><dt>Experiments</dt><dd>{xs["running"]} running'
            f'<span>{xs["ready"]} ready · {c["problems"]} schedule problem{"s" if c["problems"] != 1 else ""}</span></dd></div>'
            "</dl>")


def render(m: dict) -> str:
    """The board as one self-contained HTML file: inline CSS and JS, the data embedded, nothing fetched."""
    today = _d(m["today"])
    as_of = f"{_DAYS[today.weekday()]}day"
    as_of = {"Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday", "Fri": "Friday",
             "Sat": "Saturday", "Sun": "Sunday"}[_DAYS[today.weekday()]] + f" {today.day} {_MONTHS_LONG[today.month - 1]} {today.year}"
    c = m["counts"]
    summary = (f'{c["projects"]} project{"s" if c["projects"] != 1 else ""} · {c["experiments"]} experiment'
               f'{"s" if c["experiments"] != 1 else ""} · {c["ideas"]} idea{"s" if c["ideas"] != 1 else ""} · '
               f'{c["reviews"]} review{"s" if c["reviews"] != 1 else ""}')
    tabs = "".join(f'<a role="tab" id="tab-{k}" href="#{k}" aria-controls="view-{k}" aria-selected="{"true" if k == "overview" else "false"}"'
                   f'{"" if k == "overview" else " tabindex=\"-1\""}>{esc(label)}'
                   + (f'<span class="count">{n}</span>' if n else "") + "</a>"
                   for (k, label), n in zip(TABS, (c["projects"], c["projects"], c["experiments"], c["deadlines_upcoming"])))
    views = {"overview": _overview(m), "projects": _projects(m), "experiments": _experiments(m), "deadlines": _deadlines(m)}
    sections = "".join(f'<section class="view" id="view-{k}" role="tabpanel" aria-labelledby="tab-{k}" tabindex="0">'
                       f'<a class="anchor" id="{k}"></a>{views[k]}</section>' for k, _ in TABS)
    data = (json.dumps(m, ensure_ascii=True, separators=(",", ":"))      # no <, > or & left to end the script early
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<meta name=\"color-scheme\" content=\"light dark\">\n<meta name=\"referrer\" content=\"no-referrer\">\n"
        f"<meta name=\"generator\" content=\"{esc(m.get('generator', 'brutal-scholar'))}\">\n"
        f"<title>Research board · {esc(m['today'])}</title>\n<style>{CSS}</style>\n</head>\n<body>\n"
        "<a class=\"skip\" href=\"#main\">Skip to the board</a>\n"
        "<header class=\"top\"><div class=\"wrap\"><div class=\"brand\"><div><p class=\"eyebrow\">brutal-scholar</p>"
        f"<h1>Research board</h1></div><p class=\"asof\">As of {esc(as_of)}<br><span>{esc(summary)}</span></p></div>"
        f"{'' if m['empty'] else _metrics(m)}</div>"
        f"<nav class=\"tabs\" aria-label=\"Board views\"><div class=\"wrap\" role=\"tablist\">{tabs}</div></nav></header>\n"
        f"<main id=\"main\" class=\"wrap\">{sections}</main>\n"
        "<footer class=\"wrap foot\"><p>Built from plain files by <code>brutal-scholar board build</code>. Ideas appear "
        "by id and state only; drafts and reviews by counts and stage names. Rebuild the board instead of editing it.</p></footer>\n"
        f"<script type=\"application/json\" id=\"board-data\">{data}</script>\n<script>{JS}</script>\n</body>\n</html>\n"
    )


CSS = r"""
:root{
  --bg:#f5f4ef;--surface:#fffefa;--surface-2:#efede6;--ink:#1c1b18;--ink-2:#45423b;--muted:#68645b;
  --line:#e1ded4;--line-2:#cfcabd;--accent:#27467a;--accent-soft:#e5ebf5;
  --hot:#b3261e;--hot-soft:#fbe8e5;--warm:#8a5300;--warm-soft:#fbefd9;--calm:#2c5a86;--calm-soft:#e6eef7;
  --ok:#2b6a3d;--ok-soft:#e2f1e6;--run:#5a3ea6;--run-soft:#ebe5f8;
  --serif:"Iowan Old Style","Palatino Linotype",Palatino,"Book Antiqua",Georgia,serif;
  --sans:system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  --mono:ui-monospace,"Cascadia Mono","SF Mono",Menlo,Consolas,monospace;
  --radius:10px;--shadow:0 1px 0 rgba(28,27,24,.04),0 1px 3px rgba(28,27,24,.06);
}
@media (prefers-color-scheme:dark){:root{
  --bg:#111215;--surface:#17191c;--surface-2:#1f2125;--ink:#ecebe6;--ink-2:#cbc8c0;--muted:#a19d93;
  --line:#2a2d32;--line-2:#3b3f45;--accent:#a3bdfb;--accent-soft:#1d2637;
  --hot:#ff9388;--hot-soft:#3a1c1a;--warm:#efc56f;--warm-soft:#33280f;--calm:#93badf;--calm-soft:#172433;
  --ok:#8bd6a0;--ok-soft:#15281b;--run:#c6b5ff;--run-soft:#241e3a;--shadow:none;
}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--sans);font-variant-numeric:tabular-nums}
a{color:var(--accent);text-underline-offset:2px}
a:focus-visible,[role=tab]:focus-visible,.view:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
code{font:12.5px/1.4 var(--mono);background:var(--surface-2);border:1px solid var(--line);border-radius:5px;padding:1px 5px;overflow-wrap:anywhere}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px}
.skip{position:absolute;left:-9999px}.skip:focus{left:12px;top:12px;z-index:9;background:var(--surface);padding:8px 12px;border-radius:6px}
.top{background:var(--surface);border-bottom:1px solid var(--line)}
.brand{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;padding:26px 0 18px;flex-wrap:wrap}
.eyebrow{margin:0 0 2px;font:600 11px/1 var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
h1{margin:0;font:600 34px/1.1 var(--serif);letter-spacing:-.01em}
.asof{margin:0;text-align:right;color:var(--ink-2);font-size:13px}.asof span{color:var(--muted)}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);margin:0 0 18px;border:1px solid var(--line);border-radius:var(--radius);background:var(--bg)}
.metric{padding:12px 16px;border-left:1px solid var(--line)}.metric:first-child{border-left:0}
.metric dt{font:600 11px/1.2 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.metric dd{margin:4px 0 0;font:600 22px/1.15 var(--serif)}
.metric dd span{display:block;font:400 12.5px/1.4 var(--sans);color:var(--muted);margin-top:2px}
.metric.u-hot dd{color:var(--hot)}.metric.u-warm dd{color:var(--warm)}
.tabs{position:sticky;top:0;z-index:5;background:var(--surface);border-top:1px solid var(--line);box-shadow:0 1px 0 var(--line)}
.tabs .wrap{display:flex;gap:4px;overflow-x:auto;scrollbar-width:none}
[role=tab]{display:inline-flex;align-items:center;gap:8px;padding:12px 14px 11px;color:var(--ink-2);text-decoration:none;font-weight:600;font-size:14px;border-bottom:2px solid transparent;white-space:nowrap}
[role=tab]:hover{color:var(--ink)}
[role=tab][aria-selected=true]{color:var(--ink);border-bottom-color:var(--accent)}
.count{font:600 11px/1 var(--mono);padding:3px 6px;border-radius:10px;background:var(--surface-2);color:var(--muted)}
main.wrap{padding-top:30px;padding-bottom:28px}
.view{outline:none}.anchor{display:block;position:relative;top:-60px;visibility:hidden}
.js .view[hidden]{display:none}
.section-head{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap;margin:0 0 14px}
.section-head h2{margin:0;font:600 22px/1.2 var(--serif)}.section-head p{margin:0;color:var(--muted);font-size:13px;max-width:60ch}
.cards{list-style:none;margin:0;padding:0;display:grid;gap:12px}
.card{display:grid;grid-template-columns:58px 1fr;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);position:relative;overflow:hidden}
.card::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--line-2)}
.card.u-hot::before{background:var(--hot)}.card.u-warm::before{background:var(--warm)}.card.u-calm::before{background:var(--calm)}
.card.dim{opacity:.72}
.rank{padding:16px 0 0 18px;font:600 24px/1 var(--serif);color:var(--muted)}
.card-main{padding:16px 18px 14px 4px;min-width:0}
.card-head{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}
.ptitle{margin:0 0 6px;font:600 20px/1.25 var(--serif)}.ptitle a{color:var(--ink);text-decoration:none}.ptitle a:hover{text-decoration:underline}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chips span{font-size:12px;line-height:1;padding:4px 8px;border-radius:999px;border:1px solid var(--line);color:var(--ink-2);background:var(--bg)}
.chips .stage{font-weight:600;color:var(--accent);border-color:transparent;background:var(--accent-soft)}
.chips .pin{color:var(--warm);background:var(--warm-soft);border-color:transparent;font-weight:600}
.chips .slug{font-family:var(--mono);color:var(--muted)}
.due{text-align:right;min-width:120px;flex-shrink:0}
.due-n{font:600 30px/1 var(--serif)}.due-u{font-size:13px;margin-left:4px;color:var(--ink-2)}
.due-l{display:block;font-size:12px;color:var(--muted);margin-top:4px}
.due.u-hot .due-n{color:var(--hot)}.due.u-warm .due-n{color:var(--warm)}.due.u-calm .due-n{color:var(--calm)}.due.u-none .due-n{color:var(--line-2)}
.track{display:flex;gap:3px;margin:12px 0 10px;max-width:420px}
.track span{flex:1;height:5px;border-radius:3px;background:var(--surface-2);border:1px solid var(--line)}
.track span.on{background:var(--accent);border-color:var(--accent);opacity:.45}.track span.now{background:var(--accent);border-color:var(--accent)}
.track.paused span{background:repeating-linear-gradient(135deg,var(--surface-2) 0 3px,var(--line) 3px 6px)}
.track.mini{display:inline-flex;gap:2px;margin:0 6px 0 0;vertical-align:middle;width:90px}.track.mini span{height:6px}
.why{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.reasons{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:6px}
.reasons li{font-size:12.5px;padding:3px 8px 3px 3px;border-radius:6px;background:var(--bg);border:1px solid var(--line);color:var(--ink-2)}
.reasons b{display:inline-block;font:600 11.5px/1 var(--mono);padding:3px 5px;border-radius:4px;background:var(--accent-soft);color:var(--accent);margin-right:4px}
.reasons li.quiet{padding-left:8px}
.score{font-size:12px;color:var(--muted);white-space:nowrap}.score b{font:600 16px var(--serif);color:var(--ink)}
.facts{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:0;margin:14px 0 0;border-top:1px solid var(--line);padding-top:10px}
.facts div{padding-right:12px;min-width:0}
.facts dt{font:600 10.5px/1.3 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.facts dd{margin:3px 0 0;font-size:13px;color:var(--ink-2)}
.facts strong{font:600 18px/1.2 var(--serif);color:var(--ink);margin-right:6px}
.facts .n-alert{color:var(--accent)}.facts .n-hot{color:var(--hot)}
.fx{font-size:12.5px;color:var(--muted)}.warn{color:var(--warm);font-style:normal;font-weight:600}
.bar{display:flex;height:6px;border-radius:3px;overflow:hidden;margin:6px 0 4px;background:var(--surface-2);max-width:160px}
.bar-empty{border:1px dashed var(--line-2);background:transparent}
.seg{display:block}
.s-planned{--c:var(--muted);--cs:var(--surface-2)}.s-ready{--c:var(--accent);--cs:var(--accent-soft)}.s-running{--c:var(--run);--cs:var(--run-soft)}
.s-done{--c:var(--ok);--cs:var(--ok-soft)}.s-failed{--c:var(--hot);--cs:var(--hot-soft)}.s-dropped{--c:var(--line-2);--cs:var(--surface-2)}
.seg{background:var(--c)}
.status{display:inline-block;font:600 11.5px/1 var(--sans);padding:4px 7px;border-radius:5px;color:var(--c);background:var(--cs)}
.status.s-dropped{text-decoration:line-through;color:var(--muted)}
.aside{color:var(--muted);font-size:13px;margin:14px 2px 0}
.quiet{color:var(--muted)}
.empty{background:var(--surface);border:1px dashed var(--line-2);border-radius:var(--radius);padding:28px 30px;max-width:760px}
.empty h2{margin:0 0 8px;font:600 24px/1.2 var(--serif)}.empty p{color:var(--ink-2);margin:0 0 12px;max-width:62ch}
.empty ol{margin:0;padding-left:20px;color:var(--ink-2)}.empty li{margin:6px 0}
.jump ul{list-style:none;margin:0 0 18px;padding:0;display:flex;flex-wrap:wrap;gap:6px}
.jump a{display:inline-block;font-size:13px;padding:5px 10px;border-radius:999px;background:var(--surface);border:1px solid var(--line);text-decoration:none;color:var(--ink-2)}
.jump a:hover{border-color:var(--accent);color:var(--ink)}
.id{font:12px/1.3 var(--mono);color:var(--muted)}
.project{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);margin:0 0 18px;box-shadow:var(--shadow);scroll-margin-top:60px}
.phead{display:flex;gap:14px;align-items:flex-start;padding:16px 18px;border-bottom:1px solid var(--line)}
.phead h3{margin:0 0 6px;font:600 22px/1.2 var(--serif)}.phead>div:nth-child(2){flex:1;min-width:0}
.rank-sm{font:600 18px/1.4 var(--serif);color:var(--muted)}.pscore{font-size:12px;color:var(--muted);white-space:nowrap}.pscore b{font:600 18px var(--serif);color:var(--ink)}
.pgrid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr))}
.panel{padding:14px 18px;border-right:1px solid var(--line);border-bottom:1px solid var(--line);min-width:0}
.panel.wide{grid-column:span 2}
.panel h4{margin:0 0 8px;font:600 11px/1.3 var(--sans);letter-spacing:.07em;text-transform:uppercase;color:var(--muted)}
.panel.hot h4{color:var(--hot)}
.panel p{margin:0;font-size:13.5px}.big{font:600 24px var(--serif)}
.plain{margin:0;padding-left:18px;font-size:13.5px}.plain li{margin:3px 0}
.dates{list-style:none;margin:0;padding:0;font-size:13px}
.dates li{display:grid;grid-template-columns:1fr auto;column-gap:8px;padding:4px 0;border-bottom:1px dotted var(--line)}
.dates .d{font-family:var(--mono);font-size:12px;color:var(--ink-2)}.dates .left{color:var(--muted);white-space:nowrap;text-align:right}
.dates .what{grid-column:1/-1;color:var(--ink-2)}
.drafts{list-style:none;margin:0;padding:0;font-size:13px}.drafts li{display:grid;gap:2px;padding:4px 0;border-bottom:1px dotted var(--line)}
.dr-stage{display:flex;align-items:center}.lib{margin-top:12px!important}
.dates .u-hot .left{color:var(--hot);font-weight:600}.dates .u-warm .left{color:var(--warm);font-weight:600}
.tags{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:6px}
.tags li{font-size:12.5px;padding:3px 8px;border-radius:6px;background:var(--bg);border:1px solid var(--line)}
.tbl{width:100%;border-collapse:collapse;font-size:13px}
.tbl th{text-align:left;font:600 10.5px/1.3 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--muted);padding:4px 8px 6px 0;border-bottom:1px solid var(--line)}
.tbl td{padding:6px 8px 6px 0;border-bottom:1px dotted var(--line);vertical-align:top}
.nowrap{white-space:nowrap}
.xp{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px 18px;margin:0 0 18px;box-shadow:var(--shadow)}
.xhead{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
.xhead h3{margin:0;font:600 20px/1.2 var(--serif)}.xhead p{margin:0;font-size:13px}
.xp h4{margin:18px 0 8px;font:600 11px/1.3 var(--sans);letter-spacing:.07em;text-transform:uppercase;color:var(--muted)}
.stats{display:flex;flex-wrap:wrap;gap:8px 28px;margin:12px 0 0}
.stats dt{font:600 10.5px/1.3 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.stats dd{margin:2px 0 0;font-size:14px}.stats .fx{display:block}
.problems{list-style:none;margin:12px 0 0;padding:0;display:grid;gap:6px}
.problems li{font-size:13px;padding:7px 10px;border-radius:7px;background:var(--warm-soft);color:var(--ink);border-left:3px solid var(--warm)}
.problems li.pk-cycle,.problems li.pk-cannot_be_met,.problems li.pk-deadline_past,.problems li.pk-missing_dependency{background:var(--hot-soft);border-left-color:var(--hot)}
.pk{font:600 10.5px/1 var(--mono);text-transform:uppercase;letter-spacing:.05em;margin-right:6px;color:var(--ink-2)}
.ok-line{margin:12px 0 0;font-size:13px;color:var(--ok)}
.dag-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:8px;background:var(--bg);padding:6px}
.dag{display:block;max-width:none;font-family:var(--sans)}
.dag .edge{fill:none;stroke:var(--line-2);stroke-width:1.6}.dag .edge.bad{stroke:var(--hot);stroke-dasharray:4 3}
.dag .arrow{fill:var(--line-2)}.dag .arrow.bad{fill:var(--hot)}
.dag .node rect{fill:var(--surface);stroke:var(--line-2)}.dag .node .band{fill:var(--c);stroke:none}
.dag .node.cyc rect:first-of-type,.dag .node.late rect:first-of-type{stroke:var(--hot);stroke-width:1.6}
.dag .nid{font:600 10.5px var(--mono);fill:var(--muted)}.dag .nt{font-size:12.5px;fill:var(--ink)}
.dag .node.s-dropped .nt{text-decoration:line-through;fill:var(--muted)}
.tl{border:1px solid var(--line);border-radius:8px;padding:8px 10px;position:relative;background:var(--bg)}
.tl-row{display:grid;grid-template-columns:minmax(140px,30%) 1fr 120px;gap:10px;align-items:center;min-height:28px}
.tl-label{font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tl-track{position:relative;height:20px;border-left:1px solid var(--line)}
.tl-when{font-size:12px;color:var(--ink-2);white-space:nowrap}
.tl-axis{min-height:22px;border-bottom:1px solid var(--line);margin-bottom:4px}
.tick{position:absolute;top:2px;font:11px/1 var(--mono);color:var(--muted);padding-left:3px;border-left:1px solid var(--line-2);height:16px;white-space:nowrap}
.tl-bar{position:absolute;top:4px;height:12px;border-radius:3px;background:var(--c);opacity:.9}
.tl-bar.latest{background:var(--cs);border:1.5px dashed var(--c)}
.tl-bar.late{background:repeating-linear-gradient(135deg,var(--hot) 0 4px,var(--hot-soft) 4px 8px);border:0}
.tl-marks{position:absolute;inset:8px 10px;display:grid;grid-template-columns:minmax(140px,30%) 1fr 120px;gap:10px;pointer-events:none}
.tl-marks .tl-track{height:auto;border:0}
.mark{position:absolute;top:0;bottom:0;width:0;border-left:2px solid var(--accent)}
.mark.mk-dl{border-left-color:var(--hot)}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:8px;font-size:12px;color:var(--muted)}
.lg{display:inline-block;width:18px;height:9px;border-radius:2px;margin-right:6px;vertical-align:middle}
.lg-solid{background:var(--ink-2)}.lg-latest{border:1.5px dashed var(--ink-2);background:var(--surface-2)}
.lg-late{background:repeating-linear-gradient(135deg,var(--hot) 0 3px,var(--hot-soft) 3px 6px)}
.lg-today{width:2px;background:var(--accent)}.lg-dl{width:2px;background:var(--hot)}
.month{margin:18px 0 8px;font:600 13px/1.3 var(--sans);letter-spacing:.06em;text-transform:uppercase;color:var(--muted)}
.dls{list-style:none;margin:0;padding:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden}
.dl{display:grid;grid-template-columns:56px 1fr auto;gap:14px;align-items:center;padding:10px 16px;border-top:1px solid var(--line)}
.dl:first-child{border-top:0}
.dl-date{text-align:center;border-right:1px solid var(--line);padding-right:10px}
.dow{display:block;font:600 10.5px/1 var(--sans);letter-spacing:.07em;text-transform:uppercase;color:var(--muted)}
.dom{display:block;font:600 24px/1.1 var(--serif)}
.dl-what{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.kind{font-size:12px;padding:2px 7px;border-radius:5px;background:var(--surface-2);color:var(--ink-2)}
.k-paper,.k-abstract{background:var(--accent-soft);color:var(--accent);font-weight:600}
.k-camera_ready,.k-rebuttal{background:var(--run-soft);color:var(--run);font-weight:600}
.ptag{font:12px/1 var(--mono);padding:3px 7px;border-radius:999px;border:1px solid var(--line);text-decoration:none}
.dl-title{font-size:13px;color:var(--ink-2);margin-top:2px}
.dl-links{font-size:12.5px;margin-top:3px}
.dl-left{font-weight:600;font-size:13px;white-space:nowrap;color:var(--ink-2)}
.dl.u-hot .dl-left,.dl.u-hot .dom{color:var(--hot)}.dl.u-warm .dl-left{color:var(--warm)}
.dl.u-event .dom{color:var(--muted)}
.past{margin-top:22px}.past summary{cursor:pointer;color:var(--muted);font-size:13px}
.past .dl{opacity:.7}
.foot{color:var(--muted);font-size:12px;padding-bottom:30px}.foot p{border-top:1px solid var(--line);padding-top:14px;margin:0}
@media (max-width:900px){
  .metrics{grid-template-columns:repeat(2,1fr)}.metric:nth-child(3){border-left:0}.metric:nth-child(n+3){border-top:1px solid var(--line)}
  .facts{grid-template-columns:repeat(3,minmax(0,1fr));row-gap:10px}
  .pgrid{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media (max-width:600px){
  .wrap{padding:0 14px}h1{font-size:28px}.asof{text-align:left}
  .card{grid-template-columns:1fr}.rank{position:absolute;right:14px;bottom:12px;padding:0;font-size:18px;opacity:.6}
  .card-main{padding:14px 14px 12px 16px}.card-head{flex-direction:column;gap:8px}.due{text-align:left}
  .why{flex-direction:column}.facts{grid-template-columns:repeat(2,minmax(0,1fr))}
  .pgrid{grid-template-columns:1fr}.panel.wide{grid-column:auto}
  .tl-row,.tl-marks{grid-template-columns:96px 1fr}.tl-when{display:none}.tick.minor{display:none}
  .dl{grid-template-columns:44px 1fr;gap:10px}.dl-left{grid-column:2}
  .phead{flex-wrap:wrap}
}
@media print{
  .tabs,.skip{display:none}.js .view[hidden]{display:block}body{background:#fff}
  .card,.project,.xp{break-inside:avoid;box-shadow:none}
}
"""

JS = r"""
(function(){
  var root=document.documentElement;root.className+=' js';
  var tabs=[].slice.call(document.querySelectorAll('[role="tab"]'));
  var names=tabs.map(function(t){return t.getAttribute('href').slice(1);});
  function show(name,focus,remember){
    if(names.indexOf(name)<0)name='overview';
    tabs.forEach(function(t,i){
      var on=names[i]===name,view=document.getElementById(t.getAttribute('aria-controls'));
      t.setAttribute('aria-selected',on?'true':'false');t.tabIndex=on?0:-1;
      if(view){if(on)view.removeAttribute('hidden');else view.setAttribute('hidden','');}
      if(on&&focus)t.focus();
    });
    if(remember){try{history.replaceState(null,'','#'+name);}catch(e){}}
  }
  tabs.forEach(function(t,i){
    t.addEventListener('click',function(e){e.preventDefault();show(names[i],false,true);window.scrollTo(0,0);});
    t.addEventListener('keydown',function(e){
      var k=e.key,j=i;
      if(k==='ArrowRight')j=(i+1)%tabs.length;else if(k==='ArrowLeft')j=(i-1+tabs.length)%tabs.length;
      else if(k==='Home')j=0;else if(k==='End')j=tabs.length-1;else return;
      e.preventDefault();show(names[j],true,true);
    });
  });
  document.addEventListener('click',function(e){
    var a=e.target.closest?e.target.closest('a[data-tab],.jump a'):null;if(!a)return;
    var id=a.getAttribute('href').slice(1),el=document.getElementById(id);if(!el)return;
    e.preventDefault();show(a.getAttribute('data-tab')||'projects',false,true);el.scrollIntoView({block:'start'});
  });
  var h=(location.hash||'').slice(1);
  if(h.indexOf('p-')===0){show('projects');var el=document.getElementById(h);if(el)el.scrollIntoView();}
  else{show(h||'overview');window.addEventListener('load',function(){window.scrollTo(0,0);});}
})();
"""
