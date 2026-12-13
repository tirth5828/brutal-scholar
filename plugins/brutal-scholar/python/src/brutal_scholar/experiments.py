"""Experiments: planned evidence for a project. WORKSTREAM F owns this file.

experiments/exp-NNNN.md     front matter (below) + the researcher's notes as the body

    id, project, title, supports: [str], status, depends_on: [id],
    compute: {gpu_type, gpu_count, hours, memory_gb}, storage_gb, start, end, results, created, updated

A results folder holding `status.json` ({"status": "..."}) overrides the record's
status when read, so a training script can report "running" or "done" by writing
one small file. This module plans and tracks only: it never launches, stops or
watches a run.

The schedule works backward from the deadline: an experiment's latest start is
min(deadline, its successors' latest starts) minus its duration in days (from
start and end when both are given, else hours / 24 rounded up, at least 1).
Every bad graph (a cycle, a missing dependency, no deadline, a past deadline) is
reported as a problem; nothing here loops or raises on one.
"""
from __future__ import annotations

import heapq
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

from . import projects
from .errors import NotFound, UsageError
from .fsutil import read_text, write_text_atomic
from .paths import DataPaths
from .records import BadRecord, next_id, read_record, write_record

STATUSES = ("planned", "ready", "running", "done", "failed", "dropped")
OPEN = ("planned", "ready", "running", "failed")           # still needs time on the calendar
ID = re.compile(r"exp-[0-9]{4,9}")                     # an id becomes a file name: checked with fullmatch
_FILE = re.compile(r"(exp-[0-9]{4,9})\.md")
GPU_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,23}")  # one short word such as A100 or H100-80GB
_GPU = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]{0,23})(?::([0-9]{1,4}))?")
TITLE_MAX = 200


# -- ids and files --------------------------------------------------------------------
def normalize_id(ref) -> str:
    """`ref` when it is an experiment id (exp- and at least four digits); a UsageError otherwise."""
    text = str(ref or "").strip()
    if not ID.fullmatch(text):
        raise UsageError(f"{text[:40]!r} is not an experiment id.", "Give it like exp-0007.")
    return text


def exp_file(paths: DataPaths, exp_id: str) -> Path:
    return paths.experiments / f"{exp_id}.md"


def _num(value, *, whole=False):
    if value in (None, ""):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(n) or n < 0:
        return None
    return int(n) if whole else (int(n) if n.is_integer() else round(n, 3))


def normalize(meta: dict, exp_id: str) -> dict:
    compute = meta.get("compute") if isinstance(meta.get("compute"), dict) else {}
    status = str(meta.get("status") or "planned").strip().lower()
    gpu_type = _gpu_type(compute.get("gpu_type"))
    return {
        "id": exp_id,
        "project": str(meta.get("project") or ""),
        "title": str(meta.get("title") or exp_id),
        "supports": [str(x) for x in (meta.get("supports") or []) if str(x).strip()]
        if isinstance(meta.get("supports"), list) else ([str(meta["supports"])] if meta.get("supports") else []),
        "status": status if status in STATUSES else "planned",
        "depends_on": _deps(meta.get("depends_on")),
        "compute": {"gpu_type": gpu_type,
                    "gpu_count": (_num(compute.get("gpu_count"), whole=True) or 1) if gpu_type else None,
                    "hours": _num(compute.get("hours")),
                    "memory_gb": _num(compute.get("memory_gb"))},
        "storage_gb": _num(meta.get("storage_gb")),
        "start": projects.iso(projects.day_or_none(meta.get("start"))),
        "end": projects.iso(projects.day_or_none(meta.get("end"))),
        "results": str(meta["results"]) if meta.get("results") else None,
        "created": projects.iso(projects.day_or_none(meta.get("created"))),
        "updated": projects.iso(projects.day_or_none(meta.get("updated"))),
    }


def _gpu_type(value) -> str | None:
    """A GPU type as one short word (A100, H100-80GB); anything else a hand edit left reads as "other"."""
    text = projects.guard(value, 24) if value not in (None, "") else ""
    if not text:
        return None
    return text if GPU_TYPE.fullmatch(text) else "other"


def _deps(value) -> list[str]:
    items = value if isinstance(value, list) else ([value] if value else [])
    out = []
    for item in items:
        try:
            i = normalize_id(item)
        except UsageError:
            i = projects.guard(item, 40)          # reported as a missing dependency, never used as a path
        if i and i not in out:
            out.append(i)
    return out


def results_status(paths: DataPaths, results: str | None) -> tuple[str | None, str | None]:
    """(status from <results>/status.json, a note when that file is there but unusable)."""
    if not results:
        return None, None
    if str(results).strip().replace("\\", "/").startswith("//"):
        return None, "the results folder is a network (UNC) path, which is never read; the record's status is used."
    folder = Path(results).expanduser()
    if not folder.is_absolute():
        folder = paths.root / folder
    f = folder / "status.json"
    try:
        data = json.loads(read_text(f))
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeError, ValueError):
        return None, f"{f.name} in the results folder could not be read; the record's status is used."
    status = str((data or {}).get("status") or "").strip().lower() if isinstance(data, dict) else ""
    if status in STATUSES:
        return status, None
    return None, f"{f.name} in the results folder holds no known status; the record's status is used."


def _with_status(paths: DataPaths, meta: dict, warn=None) -> dict:
    meta = dict(meta)
    meta["status_record"] = meta["status"]
    status, note = results_status(paths, meta.get("results"))
    if note and warn:
        warn(f"{meta['id']}: {note}")
    meta["status"], meta["status_source"] = (status, "results") if status else (meta["status"], "record")
    return meta


def load(paths: DataPaths, ref, warn=None) -> tuple[dict, str]:
    exp_id = normalize_id(ref)
    f = exp_file(paths, exp_id)
    if not f.is_file():
        raise NotFound(f"No experiment {exp_id}.", "List them with `brutal-scholar experiment list`.")
    meta, body = read_record(f)
    return _with_status(paths, normalize(meta, exp_id), warn), body


def load_all(paths: DataPaths, project: str | None = None, warn=None) -> list[dict]:
    """Every readable experiment (optionally one project's), in id order, with the effective status."""
    out = []
    try:
        files = [p for p in paths.experiments.glob("exp-*.md") if _FILE.fullmatch(p.name)]
    except OSError:
        return out
    for f in sorted(files, key=lambda p: int(p.name[4:-3])):
        try:
            meta, _ = read_record(f)
        except (BadRecord, OSError, UnicodeError) as exc:
            if warn:
                warn(f"experiments/{f.name} was skipped: {getattr(exc, 'message', exc)}")
            continue
        e = normalize(meta, _FILE.fullmatch(f.name).group(1))
        if project is None or e["project"] == project:
            out.append(_with_status(paths, e, warn))
    return out


def _parse_gpu(text: str) -> tuple[str, int]:
    m = _GPU.fullmatch(str(text or "").strip())
    if not m:
        raise UsageError(f"{str(text)[:40]!r} is not a GPU request.",
                         "Give --gpu as TYPE:COUNT with a one-word type, e.g. A100:4 or H100-80GB:8.")
    count = int(m.group(2)) if m.group(2) else 1
    if count < 1:
        raise UsageError("--gpu needs at least one GPU.", "Give --gpu as TYPE:COUNT, e.g. A100:4.")
    return m.group(1).strip(), count


def _positive(value, flag):
    if value is None:
        return None
    if not (value > 0) or math.isinf(value):
        raise UsageError(f"{flag} must be a positive number.", f"Give {flag} like 12.")
    return int(value) if float(value).is_integer() else round(float(value), 3)


def _dates(start, end) -> tuple[str | None, str | None]:
    s = projects.iso(projects.parse_day(start, "--start")) if start else None
    e = projects.iso(projects.parse_day(end, "--end")) if end else None
    if s and e and e < s:
        raise UsageError(f"--end {e} is before --start {s}.", "Give an end on or after the start.")
    return s, e


def _check_deps(paths: DataPaths, deps: list[str], own: str | None = None) -> list[str]:
    notes = []
    for d in deps:
        if d == own:
            notes.append(f"{d} depends on itself; the schedule will report a cycle.")
        elif not exp_file(paths, d).is_file():
            notes.append(f"{d} does not exist yet; the schedule will report a missing dependency.")
    return notes


def add(paths: DataPaths, project: str, *, title: str, supports=(), depends=(), gpu=None, hours=None,
        memory_gb=None, storage_gb=None, start=None, end=None) -> tuple[dict, list[str]]:
    slug = projects.find_slug(paths, project)
    title = " ".join(str(title or "").split())
    if not title:
        raise UsageError("The experiment needs a title.", "Give --title \"...\".")
    if len(title) > TITLE_MAX:
        raise UsageError(f"The title is longer than {TITLE_MAX} characters.", "Shorten it; notes go in the body.")
    gpu_type, gpu_count = _parse_gpu(gpu) if gpu else (None, None)
    s, e = _dates(start, end)
    deps = [normalize_id(d) for d in depends]
    deps = list(dict.fromkeys(deps))
    exp_id = next_id(paths.experiments, "exp")
    stamp = projects.today().isoformat()
    meta = {
        "id": exp_id, "project": slug, "title": title,
        "supports": [" ".join(str(x).split()) for x in supports if str(x).strip()],
        "status": "planned", "depends_on": deps,
        "compute": {"gpu_type": gpu_type, "gpu_count": gpu_count, "hours": _positive(hours, "--hours"),
                    "memory_gb": _positive(memory_gb, "--memory-gb")},
        "storage_gb": _positive(storage_gb, "--storage-gb"),
        "start": s, "end": e, "results": None, "created": stamp, "updated": stamp,
    }
    notes = _check_deps(paths, deps, exp_id)
    paths.experiments.mkdir(parents=True, exist_ok=True)
    write_record(exp_file(paths, exp_id), meta, "")
    return _with_status(paths, normalize(meta, exp_id)), notes


def update(paths: DataPaths, ref, *, status=None, results=None, start=None, end=None,
           depends=None) -> tuple[dict, list[str], list[str]]:
    """Change an experiment. Returns (meta, changes, notes). `start`, `end`, `results` and `depends` take "none"."""
    exp_id = normalize_id(ref)
    f = exp_file(paths, exp_id)
    if not f.is_file():
        raise NotFound(f"No experiment {exp_id}.", "List them with `brutal-scholar experiment list`.")
    raw, body = read_record(f)
    changes, notes = [], []
    if status is not None:
        if status not in STATUSES:
            raise UsageError(f"{status!r} is not a status.", f"Use one of: {', '.join(STATUSES)}.")
        raw["status"] = status
        changes.append(f"status {status}")
    if results is not None:
        if str(results).strip().lower() in ("none", ""):
            raw["results"] = None
            changes.append("results cleared")
        else:
            p = Path(projects.check_local_path(results, "--results")).expanduser()
            raw["results"] = str(p.resolve() if p.exists() else p).replace("\\", "/")
            if not p.exists():
                notes.append(f"{str(results)[:120]} does not exist yet; it is recorded as given.")
            changes.append(f"results {raw['results']}")
    cur = normalize(raw, exp_id)
    s, e = cur["start"], cur["end"]
    for flag, value in (("--start", start), ("--end", end)):
        if value is None:
            continue
        clear = str(value).strip().lower() in ("none", "")
        day = None if clear else projects.iso(projects.parse_day(value, flag))
        if flag == "--start":
            s = day
        else:
            e = day
        changes.append(f"{flag[2:]} {day or 'cleared'}")
    if s and e and e < s:
        raise UsageError(f"The end {e} is before the start {s}.", "Give an end on or after the start.")
    raw["start"], raw["end"] = s, e
    if depends is not None:
        if [d for d in depends if str(d).strip().lower() == "none"]:
            deps = []
        else:
            deps = list(dict.fromkeys(normalize_id(d) for d in depends))
        raw["depends_on"] = deps
        changes.append("depends on " + (", ".join(deps) or "nothing"))
        notes += _check_deps(paths, deps, exp_id)
    if not changes:
        raise UsageError("Nothing to change.", "Give --status, --results, --start, --end or --depends.")
    raw["updated"] = projects.today().isoformat()
    write_record(f, raw, body)
    meta = _with_status(paths, normalize(raw, exp_id))
    if status is not None and meta["status_source"] == "results" and meta["status"] != status:
        notes.append(f"status.json in the results folder says {meta['status']}; it overrides the record when read.")
    return meta, changes, notes


def view(meta: dict, body: str | None = None) -> dict:
    out = dict(meta)
    out["duration_days"], out["duration_source"] = duration(meta)
    if body is not None:
        out["notes"] = body
    return out


# -- the schedule -----------------------------------------------------------------------
def duration(e: dict) -> tuple[int, str]:
    """Days the experiment takes: from its dates when both are given, else hours / 24 rounded up, at least 1."""
    s, t = projects.day_or_none(e.get("start")), projects.day_or_none(e.get("end"))
    if s and t and t >= s:
        return (t - s).days + 1, "dates"
    hours = (e.get("compute") or {}).get("hours")
    if hours:
        return max(1, math.ceil(float(hours) / 24)), "hours"
    return 1, "default"


def _cycles(nodes: list[str], children: dict[str, list[str]]) -> list[list[str]]:
    """Strongly connected components with more than one member, or with an edge to themselves (Kosaraju, no recursion)."""
    order, seen = [], set()
    for root in nodes:
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(children[root]))]
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                stack.pop()
                order.append(node)
            elif nxt not in seen:
                seen.add(nxt)
                stack.append((nxt, iter(children[nxt])))
    parents: dict[str, list[str]] = {n: [] for n in nodes}
    for n in nodes:
        for c in children[n]:
            parents[c].append(n)
    comps, assigned = [], set()
    for root in reversed(order):
        if root in assigned:
            continue
        comp, stack = [], [root]
        assigned.add(root)
        while stack:
            n = stack.pop()
            comp.append(n)
            for p in parents[n]:
                if p not in assigned:
                    assigned.add(p)
                    stack.append(p)
        if len(comp) > 1 or root in children[root]:
            comps.append(sorted(comp))
    return sorted(comps)


def _topo(nodes: list[str], children: dict[str, list[str]]) -> list[str]:
    indeg = {n: 0 for n in nodes}
    for n in nodes:
        for c in children[n]:
            indeg[c] += 1
    heap = [n for n in nodes if indeg[n] == 0]
    heapq.heapify(heap)
    out = []
    while heap:
        n = heapq.heappop(heap)
        out.append(n)
        for c in children[n]:
            indeg[c] -= 1
            if indeg[c] == 0:
                heapq.heappush(heap, c)
    return out


def pick_deadline(project: dict, watch: list[dict], on: date) -> tuple[date | None, str | None]:
    """The project's own deadline, else the earliest paper deadline on or after `on` among its venues."""
    own = projects.day_or_none(project.get("deadline"))
    if own:
        return own, "project"
    best = None
    for venue in project.get("venues") or []:
        for row in watch:
            d = row["dates"].get("paper") if projects.venue_matches(venue, row) else None
            if d and d >= on and (best is None or d < best[0]):
                best = (d, f"{projects.venue_label(row)} paper deadline")
    return best if best else (None, None)


def _problem(kind: str, message: str, ids=(), **facts) -> dict:
    """One problem: its kind, a message, the experiment ids, and the facts the message was built from."""
    return {"kind": kind, "message": message, "experiments": list(ids), **facts}


def schedule(paths: DataPaths, ref, *, warn=None, watch=None, everything=None) -> dict:
    """Dependency order, dates backward from the deadline, totals and problems for one project."""
    project, _ = projects.load(paths, ref, warn)
    project.pop("_extra", None)
    slug = project["id"]
    on = projects.today()
    watch = projects.watch_list(paths, warn) if watch is None else watch
    everything = load_all(paths, warn=warn) if everything is None else everything
    by_id = {e["id"]: e for e in everything}
    mine = [e for e in everything if e["project"] == slug]
    problems: list[dict] = []

    deadline, source = pick_deadline(project, watch, on)
    open_ids = [e["id"] for e in mine if e["status"] in OPEN]
    if not open_ids:
        pass                                   # nothing left to place on the calendar: no date problem to report
    elif deadline is None:
        problems.append(_problem("no_deadline", "No deadline: dates cannot be computed. Set one with "
                                 f"`brutal-scholar project set {slug} --deadline YYYY-MM-DD`."))
    elif deadline < on:
        problems.append(_problem("deadline_past", f"The deadline {deadline.isoformat()} has passed; "
                                 "every open experiment is late. Set a new one with `project set --deadline`.",
                                 deadline=deadline.isoformat()))

    children: dict[str, list[str]] = {i: [] for i in open_ids}
    parents: dict[str, list[str]] = {i: [] for i in open_ids}
    for i in open_ids:
        for dep in by_id[i]["depends_on"]:
            d = by_id.get(dep)
            if dep == i:
                children[i].append(i)
            elif d is None:
                problems.append(_problem("missing_dependency", f"{i} depends on {dep}, which does not exist.", [i],
                                         dependency=dep))
            elif d["status"] == "done":
                continue
            elif d["status"] == "dropped":
                problems.append(_problem("dropped_dependency", f"{i} depends on {dep}, which was dropped.", [i, dep],
                                         dependency=dep))
            elif d["project"] != slug:
                problems.append(_problem("external_dependency", f"{i} depends on {dep} from another project; "
                                         "it is not scheduled here.", [i, dep], dependency=dep))
            elif i not in children[dep]:
                children[dep].append(i)
                parents[i].append(dep)

    cycles = _cycles(open_ids, children)
    in_cycle = {n for c in cycles for n in c}
    for c in cycles:
        loop = " -> ".join(c + [c[0]]) if len(c) > 1 else f"{c[0]} -> {c[0]}"
        problems.append(_problem("cycle", f"{loop} form a cycle; their dates cannot be computed.", c))

    dag = [n for n in open_ids if n not in in_cycle]
    dag_children = {n: [c for c in children[n] if c not in in_cycle] for n in dag}
    order = _topo(dag, dag_children)
    dur = {e["id"]: duration(e) for e in mine}

    # backward pass: latest starts from the deadline
    latest: dict[str, date | None] = {}
    for n in reversed(order):
        if deadline is None or any(c in in_cycle or latest.get(c) is None for c in children[n] if c != n):
            latest[n] = None
            continue
        bound = min([deadline] + [latest[c] for c in children[n]])
        latest[n] = bound - timedelta(days=dur[n][0])
    # forward pass: earliest starts from today
    earliest: dict[str, date | None] = {}
    for n in order:
        e = by_id[n]
        own = projects.day_or_none(e["start"])
        if e["status"] == "running":
            earliest[n] = own or on
            continue
        if any(p in in_cycle or earliest.get(p) is None for p in parents[n]):
            earliest[n] = None
            continue
        start = max([on] + [earliest[p] + timedelta(days=dur[p][0]) for p in parents[n]])
        earliest[n] = max(start, own) if own else start

    rows = []
    for e in mine:
        i = e["id"]
        d, d_src = dur[i]
        ls = latest.get(i)
        es = earliest.get(i)
        s, t = projects.day_or_none(e["start"]), projects.day_or_none(e["end"])
        if s and t and t >= s:
            plan = (s, t)
        elif s:
            plan = (s, s + timedelta(days=d - 1))
        elif t:
            plan = (t - timedelta(days=d - 1), t)
        elif ls is not None:
            plan = (ls, ls + timedelta(days=d - 1))
        else:
            plan = None
        late = bool(e["status"] in ("planned", "ready", "failed") and ls is not None and ls < on)
        c = e["compute"]
        rows.append({
            "id": i, "title": e["title"], "status": e["status"], "status_source": e["status_source"],
            "depends_on": e["depends_on"], "supports": len(e["supports"]),
            "duration_days": d, "duration_source": d_src,
            "gpu_type": c["gpu_type"], "gpu_count": c["gpu_count"], "hours": c["hours"],
            "gpu_hours": round(c["hours"] * (c["gpu_count"] or 1), 3) if c["gpu_type"] and c["hours"] else None,
            "memory_gb": c["memory_gb"], "storage_gb": e["storage_gb"],
            "earliest_start": projects.iso(es), "latest_start": projects.iso(ls),
            "latest_finish": projects.iso(ls + timedelta(days=d - 1)) if ls else None,
            "planned_start": projects.iso(plan[0]) if plan else None,
            "planned_end": projects.iso(plan[1]) if plan else None,
            "planned_from": ("record" if (s or t) else "latest") if plan else None,
            "slack_days": (ls - es).days if ls and es else None,
            "cannot_be_met": late, "in_cycle": i in in_cycle,
        })
        if late and not (deadline and deadline < on):
            problems.append(_problem("cannot_be_met", f"{i} had to start by {ls.isoformat()} to finish before "
                                     f"{deadline.isoformat()}; it cannot be met.", [i],
                                     latest_start=ls.isoformat(), deadline=deadline.isoformat()))
        if ls and plan and e["status"] in OPEN and plan[1] > ls + timedelta(days=d - 1) and (s or t):
            finish = (ls + timedelta(days=d - 1)).isoformat()
            problems.append(_problem("late_plan", f"{i} is planned to finish {plan[1].isoformat()}, after its latest "
                                     f"finish {finish}.", [i], planned_end=plan[1].isoformat(), latest_finish=finish))

    # the same GPU type in use by two open experiments on the same days
    gpu_rows = sorted((r for r in rows if r["status"] in OPEN and r["gpu_type"] and r["planned_start"]),
                      key=lambda r: (r["gpu_type"].casefold(), r["planned_start"], r["id"]))
    for a_i, a in enumerate(gpu_rows):
        for b in gpu_rows[a_i + 1:]:
            if b["gpu_type"].casefold() != a["gpu_type"].casefold() or b["planned_start"] > a["planned_end"]:
                continue
            lo, hi = max(a["planned_start"], b["planned_start"]), min(a["planned_end"], b["planned_end"])
            problems.append(_problem("gpu_overlap", f"{a['id']} and {b['id']} both need {a['gpu_type']} GPUs "
                                     f"from {lo} to {hi}.", [a["id"], b["id"]], gpu_type=a["gpu_type"],
                                     start=lo, end=hi))

    by_status = {s: 0 for s in STATUSES}
    gpu_hours: dict[str, float] = {}
    gpu_left: dict[str, float] = {}
    other_hours = storage = 0.0
    for r in rows:
        by_status[r["status"]] += 1
        if r["status"] == "dropped":
            continue
        if r["gpu_hours"]:
            gpu_hours[r["gpu_type"]] = round(gpu_hours.get(r["gpu_type"], 0) + r["gpu_hours"], 3)
            if r["status"] != "done":
                gpu_left[r["gpu_type"]] = round(gpu_left.get(r["gpu_type"], 0) + r["gpu_hours"], 3)
        elif r["hours"]:
            other_hours += r["hours"]
        storage += r["storage_gb"] or 0
    other_hours, storage = _tidy(other_hours), _tidy(storage)
    position = {n: k for k, n in enumerate(order)}
    rows.sort(key=lambda r: (position.get(r["id"], len(order) + (0 if r["in_cycle"] else 1)), r["id"]))
    rank = {"no_deadline": 0, "deadline_past": 1, "cycle": 2, "missing_dependency": 3, "dropped_dependency": 4,
            "external_dependency": 5, "cannot_be_met": 6, "late_plan": 7, "gpu_overlap": 8}
    problems.sort(key=lambda p: (rank.get(p["kind"], 9), p["experiments"]))
    return {
        "project": slug, "title": project["title"], "today": on.isoformat(),
        "deadline": projects.iso(deadline), "deadline_source": source,
        "days_left": (deadline - on).days if deadline else None,
        "order": order + sorted(in_cycle),
        "experiments": rows,
        "totals": {"experiments": len(rows), "by_status": by_status, "gpu_hours": gpu_hours,
                   "gpu_hours_remaining": gpu_left, "other_hours": other_hours,
                   "storage_gb": storage,
                   "memory_gb_peak": max([r["memory_gb"] or 0 for r in rows if r["status"] != "dropped"] or [0]) or None},
        "problems": problems,
    }


def _tidy(n: float):
    n = round(float(n), 3)
    return int(n) if n.is_integer() else n


# -- the calendar file (RFC 5545) ------------------------------------------------------------
def _ics_text(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """Split a content line into pieces of at most 75 octets; every piece after the first starts with a space."""
    out, cur, size, limit = [], "", 0, 75
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > limit:
            out.append(cur)
            cur, size, limit = " ", 1, 75
        cur += ch
        size += n
    out.append(cur)
    return out


def _day(d: str) -> str:
    return d.replace("-", "")


def ics_text(sched: dict) -> tuple[str, int, list[str]]:
    """(the calendar, events, ids left out) for a schedule. CRLF line ends, as the RFC requires."""
    stamp = f"{_day(sched['today'])}T000000Z"
    slug = sched["project"]
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//brutal-scholar//experiments//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_ics_text(sched['title'] + ' experiments')}"]
    events, skipped = 0, []
    for r in sched["experiments"]:
        if r["status"] == "dropped" or not r["planned_start"]:
            skipped.append(r["id"])
            continue
        end = date.fromisoformat(r["planned_end"]) + timedelta(days=1)       # DTEND of an all-day event is exclusive
        desc = [f"Project: {sched['title']} ({slug})", f"Status: {r['status']}",
                f"Duration: {r['duration_days']} day(s)"]
        if r["latest_start"]:
            desc.append(f"Latest start: {r['latest_start']}; finish by {r['latest_finish']}")
        if r["gpu_type"]:
            desc.append(f"GPU: {r['gpu_type']} x{r['gpu_count']}" + (f", {r['hours']} h" if r["hours"] else ""))
        if r["storage_gb"]:
            desc.append(f"Storage: {r['storage_gb']} GB")
        if r["depends_on"]:
            desc.append("Depends on: " + ", ".join(r["depends_on"]))
        desc.append("Planned by brutal-scholar; it never launches a run.")
        lines += ["BEGIN:VEVENT", f"UID:{r['id']}.{slug}@brutal-scholar", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{_day(r['planned_start'])}", f"DTEND;VALUE=DATE:{end.strftime('%Y%m%d')}",
                  f"SUMMARY:{_ics_text(r['id'] + ': ' + r['title'])}", f"DESCRIPTION:{_ics_text(chr(10).join(desc))}",
                  "TRANSP:TRANSPARENT", "CATEGORIES:brutal-scholar,experiment", "END:VEVENT"]
        events += 1
    if sched["deadline"]:
        after = date.fromisoformat(sched["deadline"]) + timedelta(days=1)
        lines += ["BEGIN:VEVENT", f"UID:deadline.{slug}@brutal-scholar", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{_day(sched['deadline'])}", f"DTEND;VALUE=DATE:{after.strftime('%Y%m%d')}",
                  f"SUMMARY:{_ics_text('Deadline: ' + sched['title'])}",
                  f"DESCRIPTION:{_ics_text('The project deadline' if sched['deadline_source'] == 'project' else sched['deadline_source'])}",
                  "TRANSP:TRANSPARENT", "CATEGORIES:brutal-scholar,deadline", "END:VEVENT"]
        events += 1
    lines.append("END:VCALENDAR")
    folded = [piece for line in lines for piece in _fold(line)]
    return "\r\n".join(folded) + "\r\n", events, skipped


def write_ics(paths: DataPaths, ref, out=None, *, warn=None) -> dict:
    sched = schedule(paths, ref, warn=warn)
    text, events, skipped = ics_text(sched)
    if events == 0:
        return {"project": sched["project"], "path": None, "events": 0, "skipped": skipped,
                "problems": sched["problems"],
                "message": "Nothing has dates yet, so no calendar file was written. Set a deadline first."}
    target = Path(projects.check_local_path(out, "-o")).expanduser() if out else \
        paths.experiments / "ics" / f"{sched['project']}.ics"
    if target.is_dir() or target.suffix.lower() != ".ics":       # a folder: the file goes inside it
        target = target / f"{sched['project']}.ics"
    write_text_atomic(target, text)
    return {"project": sched["project"], "path": str(target.resolve()).replace("\\", "/"), "events": events,
            "skipped": skipped, "problems": sched["problems"]}
