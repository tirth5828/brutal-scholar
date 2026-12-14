"""The idea bank: seeds, ideas and their stages, as plain files. WORKSTREAM E owns this file.

Layout in the data folder:

    inbox/<YYYYMMDD-HHMMSS>-<4 hex>.md   a captured seed, waiting (front matter `captured`, `via`, then the text)
    inbox/done/                          seeds already taken in: moved here, never deleted
    ideas/idea-NNNN/idea.md              front matter (FIELDS) and free notes, with every change of state
    ideas/idea-NNNN/seed.md              the seed's text exactly as captured, byte for byte; nothing rewrites
                                         it. The inbox file's front matter is not copied: its capture time
                                         and channel go into idea.md (`captured`, `captured_via`)
    ideas/idea-NNNN/<artifacts>          intake.md, prior-work.md, tournament.json + tournament.md,
                                         forge.md, lit-review.md + refs.bib, brief.md
    ideas/idea-NNNN/old/<stamp>/         artifacts set aside by `idea set --redo`, with the stages' working files
    state/idea-runs.jsonl                one line per stage checkpoint; the daily budget counts intakes
    .cache/ideas.npz                     embeddings of ideas and waiting seeds for `idea similar` (rebuildable)

Lifecycle, as `idea set --state` enforces it:

    seed -> researched -> forged     work moves forward; a step may be skipped, never undone
    parked     needs --revisit       from seed, researched or forged
    dropped    needs --reason        from seed, researched, forged or parked
    promoted   needs a project       from researched or forged
    -> seed    the reopen            the only way out of parked, dropped and promoted

Setting the state an idea already has is allowed (a new revisit date, a fuller reason).
Nothing is deleted: a reopen keeps the old reason or date in the notes.

Stages run in order (ORDER). A stage counts as done when it was checkpointed no earlier than
every stage before it; one checkpointed before an earlier stage was redone is stale and runs again.

Every time written into idea.md, an inbox file or the run log is local time with its offset
(`stamp`); a note line's time is HH:MM with the offset. Times written as UTC by an earlier
version still read: every comparison is between aware times.

Ideas never leave the machine (ADR 0003). Nothing in this module makes a request, and the
embeddings behind `similar` are computed locally and kept apart from the shared library index.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import secrets
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator

import yaml

from .errors import BSError, NotFound, UsageError
from .fsutil import append_jsonl, create_exclusive, read_json, read_text
from .model import shown_path
from .paths import DataPaths
from .records import BadRecord, dump_record, next_id, read_record, split_front_matter, write_record
from .safety import TITLE_MAX, clean

STATES = ("seed", "researched", "forged", "promoted", "parked", "dropped")
HELD = ("parked", "dropped")                     # no stage runs on these until a reopen
OUTCOMES = ("promoted", "parked", "dropped")
MODES = ("full", "quick")
STAGES = ("intake", "prior-work", "tournament", "forge", "lit-review", "brief")
ORDER = {"full": STAGES, "quick": ("intake", "prior-work", "brief")}
CAPTURE_VIA = ("chat", "shortcut", "email", "remote")
FIELDS = ("id", "state", "mode", "created", "updated", "captured", "captured_via", "projects", "revisit",
          "drop_reason", "stages", "calls")

# What `idea set --state` allows. The same state again is always allowed.
MOVES = {
    "seed": ("researched", "forged", "parked", "dropped"),
    "researched": ("forged", "promoted", "parked", "dropped"),
    "forged": ("promoted", "parked", "dropped"),
    "parked": ("seed", "dropped"),
    "dropped": ("seed",),
    "promoted": ("seed",),
}

# The files a stage must have written before its checkpoint, and the skill that runs it.
ARTIFACTS = {"intake": ("intake.md",), "prior-work": ("prior-work.md",), "tournament": ("tournament.md",),
             "forge": ("forge.md",), "lit-review": ("lit-review.md", "refs.bib"), "brief": ("brief.md",)}
SKILLS = {"intake": "brutal-scholar:idea-intake", "prior-work": "brutal-scholar:prior-work-search",
          "tournament": "brutal-scholar:idea-tournament", "forge": "brutal-scholar:question-forge",
          "lit-review": "brutal-scholar:lit-review", "brief": "brutal-scholar:idea-brief"}
# Everything a stage may leave in the idea folder, set aside together by `idea set --redo`: its files and
# its working files (name patterns, matched without regard to case). The tournament's persona panel works in
# the idea folder itself: proposals, pooled rounds, the ruling, each round's judgments, each seat's answer.
# The forge keeps every round in forge/; prior-work and lit-review may keep working files in their folders.
STAGE_FILES = {"intake": ("intake.md",), "prior-work": ("prior-work.md", "prior-work"),
               "tournament": ("tournament.json", "tournament.md", "tournament", "panel", "panel-*", "round-*",
                              "seat-*", "seats"),
               "forge": ("forge.md", "forge"), "lit-review": ("lit-review.md", "refs.bib", "lit-review"),
               "brief": ("brief.md",)}
NEVER_SET_ASIDE = ("idea.md", "seed.md", "old")
KNOWN_FILES = ("idea.md", "seed.md", "intake.md", "prior-work.md", "tournament.json", "tournament.md",
               "forge.md", "lit-review.md", "refs.bib", "brief.md")

TEXT_SUFFIXES = (".md", ".txt")                  # what the inbox and the drop folder may hold
CLEANED_HEADING = "Cleaned seed"                 # the section of intake.md that `similar` embeds
DEADLINE_DAYS = 14                               # how far ahead the morning brief looks
VOCAB_KINDS = ("own-paper", "draft", "reference")
SIMILAR_TEXT_MAX = 4000
GIST_MAX = 80
NOTIFY_BRIEF = "brief ready: {id}"

_ID = re.compile(r"idea-[0-9]{4,}")              # the only id accepted: it becomes a folder name (fullmatch)
_FOLDER = re.compile(r"^idea-([0-9]+)$")
_NETWORK = re.compile(r"^\s*[\\/]{2}")              # \\host\share or //host/share: never touched
_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATE_HEADING = re.compile(r"(?m)^## (\d{4}-\d{2}-\d{2})\s*$")
_FRONT = re.compile(rb"\A(?:\xef\xbb\xbf)?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_MORNING = re.compile(r"^morning-(\d{4}-\d{2}-\d{2})\.md$")
_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_MODEL = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")   # a model as an agent file names it: sonnet, opus, haiku
CALLS_MAX = 10000                                 # subagent calls one `idea calls` may add

Warn = Callable[[str], None]


def _quiet(_message: str) -> None:
    pass


# -- time -------------------------------------------------------------------------------
def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def iso_exact(dt: datetime) -> str:
    """UTC, keeping fractions of a second: two seeds captured in the same second keep their order."""
    return dt.astimezone(timezone.utc).isoformat()


def stamp(dt: datetime) -> str:
    """How idea.md, the inbox files and the run log write a time: local time with its offset."""
    return dt.astimezone().replace(microsecond=0).isoformat()


def stamp_exact(dt: datetime) -> str:
    """Local time with its offset, keeping fractions of a second (a capture time)."""
    return dt.astimezone().isoformat()


def clock(dt: datetime) -> str:
    """A note line's time: HH:MM in local time with its offset, such as 14:37-05:00."""
    return dt.astimezone().timetz().replace(second=0, microsecond=0).isoformat(timespec="minutes")


def parse_time(value) -> datetime | None:
    """An aware datetime from an ISO string, a datetime or a date (YAML may give any of them)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, dtime.min).astimezone()
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_day(value) -> date | None:
    """A date from YYYY-MM-DD (or the start of an ISO time), a date or a datetime."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    m = re.match(r"^\s*(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def strict_day(text: str, flag: str) -> date:
    """A date the researcher typed: exactly YYYY-MM-DD, or a usage error."""
    m = _DAY.match(str(text or "").strip())
    day = parse_day(text) if m else None
    if day is None:
        raise UsageError(f"{clean(text, 40)!r} is not a date.", f"Give {flag} as YYYY-MM-DD, for example 2027-01-15.")
    return day


def local_day(dt: datetime) -> date:
    return dt.astimezone().date()


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, dtime.min).astimezone()


def shown(path: Path) -> str:
    return shown_path(str(path).replace("\\", "/"))


def _plain(value):
    """YAML hands back dates and datetimes for a hand-edited file: strings, so JSON can carry them."""
    if isinstance(value, datetime):
        return iso(value) if value.tzinfo else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# -- one idea ----------------------------------------------------------------------------
@dataclass
class Idea:
    id: str
    folder: Path
    meta: dict
    body: str = ""

    @property
    def state(self) -> str:
        return self.meta["state"]

    @property
    def mode(self) -> str:
        return self.meta["mode"]

    @property
    def stages(self) -> dict:
        return self.meta["stages"]

    @property
    def calls(self) -> dict:
        """{stage: {model: subagent calls}}, as `idea calls` recorded them."""
        return self.meta["calls"]

    def seed_bytes(self) -> bytes:
        try:
            return (self.folder / "seed.md").read_bytes()
        except OSError:
            return b""

    def seed_text(self) -> str:
        return self.seed_bytes().decode("utf-8", "replace").lstrip("﻿")


def norm_id(ref) -> str:
    """The id exactly as `idea-NNNN` (four digits or more), checked before any path is built from it."""
    text = ref if isinstance(ref, str) else ""
    if not _ID.fullmatch(text):
        raise UsageError(f"{clean(str(ref), 40)!r} is not an idea id.",
                         "Idea ids look like idea-0042. List them with `brutal-scholar idea list`.")
    return text


def _id_number(idea_id: str) -> int:
    m = _FOLDER.match(idea_id)
    return int(m.group(1)) if m else 0


def _normalise(meta: dict, idea_id: str) -> dict:
    m = _plain(dict(meta or {}))
    projects = m.get("projects")
    stages = m.get("stages")
    out = {
        "id": idea_id,
        "state": m.get("state") if m.get("state") in STATES else "seed",
        "mode": m.get("mode") if m.get("mode") in MODES else "full",
        "created": str(m.get("created") or ""),
        "updated": str(m.get("updated") or ""),
        "captured": str(m.get("captured") or m.get("created") or ""),
        "captured_via": m.get("captured_via") if m.get("captured_via") in CAPTURE_VIA else "chat",
        "projects": [str(p) for p in projects if str(p).strip()] if isinstance(projects, list) else [],
        "revisit": str(m["revisit"]) if m.get("revisit") else None,
        "drop_reason": str(m["drop_reason"]) if m.get("drop_reason") else None,
        "stages": {k: str(v) for k, v in stages.items() if k in STAGES and v} if isinstance(stages, dict) else {},
        "calls": _calls(m.get("calls")),
    }
    for k, v in m.items():                       # a field this version does not know is kept as it is
        out.setdefault(k, v)
    return out


def _calls(value) -> dict:
    """A {stage: {model: count}} tally from idea.md; anything else in it is dropped."""
    out = {}
    if not isinstance(value, dict):
        return out
    for stage in STAGES:
        per = value.get(stage)
        if not isinstance(per, dict):
            continue
        clean_per = {str(m): int(n) for m, n in per.items()
                     if _MODEL.match(str(m)) and isinstance(n, int) and not isinstance(n, bool) and n > 0}
        if clean_per:
            out[stage] = clean_per
    return out


def _ordered(meta: dict) -> dict:
    out = {k: meta[k] for k in FIELDS if k in meta}
    out["stages"] = {k: meta["stages"][k] for k in STAGES if k in meta.get("stages", {})}
    out["calls"] = {k: dict(meta["calls"][k]) for k in STAGES if k in meta.get("calls", {})}
    out.update({k: v for k, v in meta.items() if k not in out})
    return out


def load(paths: DataPaths, ref) -> Idea:
    idea_id = norm_id(ref)
    folder = paths.ideas / idea_id
    record = folder / "idea.md"
    if not record.is_file():
        raise NotFound(f"There is no {idea_id} in this data folder.",
                       "List the ideas with `brutal-scholar idea list`.")
    meta, body = read_record(record)
    return Idea(idea_id, folder, _normalise(meta, idea_id), body)


def iter_ideas(paths: DataPaths, warn: Warn = _quiet) -> list[Idea]:
    """Every idea, in id order. An idea.md that cannot be read is named in a warning and skipped."""
    try:
        children = [c for c in paths.ideas.iterdir() if c.is_dir() and _FOLDER.match(c.name)]
    except OSError:
        return []
    out = []
    for child in sorted(children, key=lambda c: _id_number(c.name)):
        record = child / "idea.md"
        if not record.is_file():
            continue
        try:
            meta, body = read_record(record)
        except (BadRecord, OSError, UnicodeError) as exc:
            warn(f"{child.name}/idea.md could not be read ({getattr(exc, 'message', type(exc).__name__)}); "
                 "it was left out. Fix its front matter by hand.")
            continue
        out.append(Idea(child.name, child, _normalise(meta, child.name), body))
    return out


def save(idea: Idea, now: datetime) -> None:
    idea.meta["updated"] = stamp(now)
    write_record(idea.folder / "idea.md", _ordered(idea.meta), idea.body)


def add_note(body: str, now: datetime, text: str) -> str:
    """`body` with one dated line added: under today's `## YYYY-MM-DD` heading when it ends the body."""
    day = local_day(now).isoformat()
    lines = [ln.rstrip() for ln in str(text).replace("\r\n", "\n").strip().split("\n")]
    line = f"- {clock(now)} " + "\n  ".join(lines)
    body = (body or "").rstrip()
    heads = _DATE_HEADING.findall(body)
    if heads and heads[-1] == day:
        return f"{body}\n{line}\n"
    return (body + "\n\n" if body else "") + f"## {day}\n\n{line}\n"


def gist(text: str, limit: int = GIST_MAX) -> str:
    """The first line of a seed, cleaned and cut short: enough for the researcher to know which idea it is."""
    for line in (text or "").splitlines():
        line = clean(line.lstrip("#>*- \t"), limit)
        if line:
            return line
    return ""


# -- stages --------------------------------------------------------------------------------
def plan(meta: dict) -> tuple[str | None, bool]:
    """(the next stage to run, whether it is a stale rerun). None when every stage is done."""
    latest = None
    for name in ORDER[meta["mode"]]:
        t = parse_time(meta["stages"].get(name))
        if t is None:
            return name, False
        if latest is not None and t < latest:
            return name, True
        latest = t if latest is None or t > latest else latest
    return None, False


def next_info(idea: Idea, cfg=None) -> dict:
    """The next stage to run, and the run's subagent calls against its cap (`cfg`'s, or the default)."""
    stage, stale = plan(idea.meta)
    held = idea.state in HELD
    nxt = None if held else stage
    out = {
        "id": idea.id, "state": idea.state, "mode": idea.mode, "order": list(ORDER[idea.mode]),
        "done": dict(idea.stages), "next": nxt, "stale": bool(stale and not held),
        "skill": SKILLS.get(nxt) if nxt else None, "writes": list(ARTIFACTS[nxt]) if nxt else [],
        "complete": stage is None, "held": idea.state if held else None,
        "folder": shown(idea.folder), "calls_cap": calls_cap(idea, cfg),
    }
    if held:
        out["why"] = (f"{idea.id} is {idea.state}. Reopen it with `brutal-scholar idea set {idea.id} "
                      "--state seed` before running a stage.")
    if stage is None and "brief" in idea.stages:
        out["notify"] = NOTIFY_BRIEF.format(id=idea.id)     # no topic words, ever
    return out


def checkpoint(paths: DataPaths, idea: Idea, stage: str, now: datetime, warn: Warn = _quiet, cfg=None) -> dict:
    """Mark one stage done. Its artifact must be there and not empty."""
    if stage not in STAGES:
        raise UsageError(f"{clean(stage, 40)!r} is not a stage.", "Stages: " + ", ".join(STAGES) + ".")
    if idea.state in HELD:
        raise UsageError(f"{idea.id} is {idea.state}, so no stage runs on it.",
                         f"Reopen it first: `brutal-scholar idea set {idea.id} --state seed`.")
    missing = [name for name in ARTIFACTS[stage]
               if not (idea.folder / name).is_file() or (idea.folder / name).stat().st_size == 0]
    if missing:
        raise BSError(f"{idea.id} has no {' or '.join(missing)} yet, so the {stage} stage is not done.",
                      f"Write {missing[0]} in {shown(idea.folder)} first, then checkpoint again.",
                      code="ARTIFACT_MISSING")
    if stage not in ORDER[idea.mode]:
        warn(f"The {stage} stage is not part of {idea.mode} mode; it was recorded anyway.")
    idea.stages[stage] = stamp(now)
    became = None
    if stage == "brief" and idea.state == "seed":      # a brief is what "researched" means
        idea.meta["state"] = became = "researched"
        idea.body = add_note(idea.body, now, "state seed -> researched (the brief is ready).")
    save(idea, now)
    append_jsonl(paths.idea_runs, {"at": stamp(now), "id": idea.id, "stage": stage, "mode": idea.mode})
    return {"checkpointed": stage, "at": stamp(now), "state_changed_to": became, **next_info(idea, cfg)}


def _claim_dir(parent: Path, name: str) -> Path:
    dest, n = parent / name, 2
    while dest.exists():
        dest, n = parent / f"{name}-{n}", n + 1
    return dest


def stage_items(folder: Path, stage: str) -> list[Path]:
    """The files and folders in an idea folder that belong to `stage` (STAGE_FILES), by name."""
    try:
        children = sorted(folder.iterdir(), key=lambda c: c.name)
    except OSError:
        return []
    patterns = [p.lower() for p in STAGE_FILES[stage]]
    return [c for c in children if c.name.lower() not in NEVER_SET_ASIDE and ".tmp" not in c.name
            and any(fnmatch.fnmatchcase(c.name.lower(), p) for p in patterns)]


def calls_line(calls: dict) -> str:
    """'30 subagent calls (tournament: sonnet 24, opus 6)' for a {stage: {model: n}} tally."""
    total = sum(n for per in calls.values() for n in per.values())
    parts = "; ".join(f"{stage}: " + ", ".join(f"{m} {n}" for m, n in per.items())
                      for stage, per in calls.items() if per)
    return f"{total} subagent call{'' if total == 1 else 's'} ({parts})"


def redo(idea: Idea, stage: str, now: datetime) -> dict:
    """Clear a stage's checkpoint and every later one in the idea's order. Their files and working files go to
    old/<stamp>/; their subagent-call tallies leave idea.md's front matter (the caller notes them)."""
    order = ORDER[idea.mode]
    stages = [stage] + (list(order[order.index(stage) + 1:]) if stage in order else [])
    dest = _claim_dir(idea.folder / "old", now.astimezone().strftime("%Y%m%d-%H%M%S"))
    moved, calls = [], {}
    for name in stages:
        for src in stage_items(idea.folder, name):
            dest.mkdir(parents=True, exist_ok=True)
            os.replace(src, dest / src.name)
            moved.append(src.name)
        idea.stages.pop(name, None)
        if idea.calls.get(name):
            calls[name] = idea.calls.pop(name)
    return {"stages": stages, "set_aside": moved, "into": shown(dest) if moved else None,
            "into_name": f"old/{dest.name}" if moved else None, "calls": calls}


def calls_total(idea: Idea) -> dict:
    """The run's subagent calls: in all, per model and per stage."""
    by_model: Counter = Counter()
    by_stage = {}
    for stage in STAGES:
        per = idea.calls.get(stage) or {}
        if per:
            by_stage[stage] = sum(per.values())
            by_model.update(per)
    return {"calls": sum(by_stage.values()), "by_model": dict(sorted(by_model.items())), "by_stage": by_stage}


def run_cap(cfg=None) -> int:
    """The most subagent calls one idea's run may make, all stages together (`idea_run_subagent_cap`).
    The default when the config has none, or a value that is not a whole number of at least 1."""
    from .config import IDEA_RUN_SUBAGENT_CAP
    value = getattr(cfg, "idea_run_subagent_cap", None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return IDEA_RUN_SUBAGENT_CAP
    return value


def calls_cap(idea: Idea, cfg=None) -> dict:
    """The run's recorded subagent calls against its cap: {"limit", "used", "left"}, `left` never below 0.
    The forge reads `left` before each round and stops when the round's first tries would not fit."""
    limit = run_cap(cfg)
    used = calls_total(idea)["calls"]
    return {"limit": limit, "used": used, "left": max(0, limit - used)}


def record_calls(idea: Idea, stage: str, count, model: str, now: datetime, cfg=None) -> dict:
    """Add `count` subagent calls on `model` to the stage's tally in idea.md, with a dated note line."""
    if stage not in STAGES:
        raise UsageError(f"{clean(stage, 40)!r} is not a stage.", "Stages: " + ", ".join(STAGES) + ".")
    try:
        n = int(count)
    except (TypeError, ValueError):
        n = 0
    if isinstance(count, bool) or n < 1 or n > CALLS_MAX:
        raise UsageError(f"{clean(str(count), 20)!r} is not a number of calls.",
                         f"Give how many subagent calls the stage made on this model, 1 to {CALLS_MAX}.")
    name = str(model or "").strip().lower()
    if not _MODEL.match(name):
        raise UsageError(f"{clean(str(model), 40)!r} is not a model name.",
                         "Give the model as the agent's file names it, such as sonnet, opus or haiku.")
    per = idea.calls.setdefault(stage, {})
    per[name] = per.get(name, 0) + n
    idea.body = add_note(idea.body, now, f"{stage}: {n} subagent call{'' if n == 1 else 's'} on {name}.")
    save(idea, now)
    return {"id": idea.id, "stage": stage, "added": {name: n}, "stage_calls": dict(per),
            "calls": {k: dict(v) for k, v in idea.calls.items()}, "calls_total": calls_total(idea),
            "calls_cap": calls_cap(idea, cfg)}


# -- the record as an agent sees it ----------------------------------------------------------
def summary(idea: Idea) -> dict:
    m = idea.meta
    stage, stale = plan(m)
    return {
        "id": idea.id, "state": idea.state, "mode": idea.mode, "created": m["created"], "updated": m["updated"],
        "captured": m["captured"], "captured_via": m["captured_via"],
        "projects": [clean(p, 80) for p in m["projects"]], "revisit": m["revisit"],
        "drop_reason": clean(m["drop_reason"], 600) or None, "stages": dict(idea.stages),
        "next": None if idea.state in HELD else stage, "gist": gist(idea.seed_text()),
    }


def show(idea: Idea, cfg=None) -> dict:
    artifacts = []
    try:
        children = sorted(idea.folder.iterdir(), key=lambda c: (c.name not in KNOWN_FILES,
                                                               KNOWN_FILES.index(c.name) if c.name in KNOWN_FILES
                                                               else 0, c.name))
    except OSError:
        children = []
    for child in children:
        if child.name.startswith(".") or ".tmp" in child.name:
            continue
        st = child.stat()
        artifacts.append({"name": child.name, "folder": child.is_dir(),
                          "bytes": 0 if child.is_dir() else st.st_size,
                          "modified": iso(datetime.fromtimestamp(st.st_mtime, timezone.utc))})
    return {**summary(idea), **{k: v for k, v in next_info(idea, cfg).items() if k not in ("id", "state", "mode")},
            "calls": {k: dict(v) for k, v in idea.calls.items()}, "calls_total": calls_total(idea),
            "calls_cap": calls_cap(idea, cfg), "artifacts": artifacts, "seed_path": shown(idea.folder / "seed.md"),
            "notes": clean(idea.body, 4000)}


# -- capture and the inbox ----------------------------------------------------------------------
@dataclass
class Pending:
    path: Path
    source: str                 # "inbox" or "drop"
    captured: datetime
    via: str
    seed: bytes = field(repr=False, default=b"")

    def view(self) -> dict:
        return {"file": self.path.name, "path": shown(self.path), "source": self.source,
                "captured": iso(self.captured), "via": self.via, "bytes": len(self.seed),
                "empty": not self.seed.strip(), "gist": gist(self.seed.decode("utf-8", "replace").lstrip("﻿"))}


def split_capture(raw: bytes) -> tuple[dict, bytes]:
    """(front matter, the seed's bytes). A file without a front matter mapping is all seed.

    One blank line after the closing `---` separates the front matter from the seed, as in any
    record: it is not part of the seed. A second blank line is the seed's own and is kept."""
    m = _FRONT.match(raw)
    if not m:
        return {}, raw
    try:
        meta = yaml.safe_load(m.group(1).decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return {}, raw
    if not isinstance(meta, dict):
        return {}, raw
    seed = raw[m.end():]
    if seed.startswith(b"\r\n"):
        seed = seed[2:]
    elif seed.startswith(b"\n"):
        seed = seed[1:]
    return meta, seed


def _latest_capture(inbox: Path, prefix: str) -> datetime | None:
    """The latest capture time among inbox files named for the same second."""
    latest = None
    try:
        names = list(inbox.glob(f"{prefix}-*.md"))
    except OSError:
        return None
    for f in names:
        try:
            meta, _ = split_capture(f.read_bytes())
        except OSError:
            continue
        t = parse_time(meta.get("captured"))
        if t is not None and (latest is None or t > latest):
            latest = t
    return latest


def capture(paths: DataPaths, text: str, via: str, now: datetime) -> dict:
    """One file in inbox/: a two-line front matter, one blank line, then the seed exactly as given."""
    if text is None or not text.strip():
        raise UsageError("There is nothing to capture.", "Pass the seed as text, or - to read it from standard input.")
    if via not in CAPTURE_VIA:
        raise UsageError(f"{clean(via, 20)!r} is not a capture channel.", "Use one of: " + ", ".join(CAPTURE_VIA) + ".")
    prefix = now.astimezone().strftime("%Y%m%d-%H%M%S")
    latest = _latest_capture(paths.inbox, prefix)
    if latest is not None and now <= latest:     # the clock ticks every 15.6 ms on Windows: keep the order
        now = latest + timedelta(microseconds=1)
    head = dump_record({"captured": stamp_exact(now), "via": via}) + "\n"
    for _ in range(64):
        path = paths.inbox / f"{prefix}-{secrets.token_hex(2)}.md"
        if create_exclusive(path, head + text):
            return {"file": path.name, "path": shown(path), "captured": stamp_exact(now), "via": via,
                    "bytes": len(text.encode("utf-8", "replace"))}
    raise BSError("No free name for the inbox file.", "Try the capture again.", code="INBOX_BUSY")


def drop_folder(paths: DataPaths, cfg) -> Path | None:
    raw = str(getattr(cfg, "drop_folder", "") or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_absolute() else paths.root / p


def _default_via(source: str, cfg) -> str:
    if source == "drop":
        channel = str(getattr(cfg, "capture_channel", "") or "")
        return channel if channel in CAPTURE_VIA and channel != "chat" else "shortcut"
    return "chat"


def _texts_in(folder: Path) -> list[Path]:
    try:
        children = list(folder.iterdir())
    except OSError:
        return []
    return [c for c in children if c.is_file() and not c.name.startswith((".", "~"))
            and c.suffix.lower() in TEXT_SUFFIXES and ".tmp" not in c.name]


def pending(paths: DataPaths, cfg, warn: Warn = _quiet) -> list[Pending]:
    """Seeds waiting to be taken in: inbox/ plus the drop folder, in capture order."""
    sources = [("inbox", paths.inbox)]
    drop = drop_folder(paths, cfg)
    if drop is not None:
        if drop.is_dir():
            sources.append(("drop", drop))
        else:
            warn(f"The drop folder {shown(drop)} is not there. Check that the phone's sync app is running, "
                 "or point at it again with `brutal-scholar config set drop_folder <folder>`.")
    items, seen = [], set()
    for source, folder in sources:
        for f in _texts_in(folder):
            try:
                key = os.path.normcase(str(f.resolve()))
                raw, st = f.read_bytes(), f.stat()
            except OSError as exc:
                warn(f"{f.name} in the {source} could not be read ({type(exc).__name__}); it was left out.")
                continue
            if key in seen:
                continue
            seen.add(key)
            meta, seed = split_capture(raw)
            captured = parse_time(meta.get("captured")) or \
                datetime.fromtimestamp(st.st_mtime, timezone.utc).replace(microsecond=0)
            via = meta.get("via") if meta.get("via") in CAPTURE_VIA else _default_via(source, cfg)
            items.append(Pending(f, source, captured, via, seed))
    items.sort(key=lambda p: (p.captured, p.path.name))
    return items


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _inbox_ref(paths: DataPaths, cfg, ref: str) -> tuple[str, Path | None]:
    """(the file name, its full path or None for a bare name). Checked before the file system is touched:
    a network path is refused outright (on Windows even a look at one can send the user's credentials to
    that host), and a path must name a file directly inside inbox/ or the drop folder."""
    text = str(ref or "").strip()
    outside = UsageError(f"{clean(text, 160)!r} is not a file in the inbox or the drop folder.",
                         "Pass a file name from `brutal-scholar idea inbox`.")
    if not text or "\x00" in text:
        raise outside
    if _NETWORK.match(text):
        raise UsageError("A network path is never opened as a seed.",
                         "Pass a file name from `brutal-scholar idea inbox`.", code="NETWORK_PATH")
    want = Path(text).expanduser()
    if want.drive.startswith(("\\\\", "//")):
        raise UsageError("A network path is never opened as a seed.",
                         "Pass a file name from `brutal-scholar idea inbox`.", code="NETWORK_PATH")
    if len(want.parts) == 1 and not want.drive and not want.root:
        if want.name in (".", ".."):
            raise outside
        return want.name, None
    drop = drop_folder(paths, cfg)
    homes = [paths.inbox.resolve()] + ([drop.resolve()] if drop is not None and not _NETWORK.match(str(drop))
                                       else [])
    if want.is_absolute():
        full = want.resolve()
    else:   # `inbox/<file>` as demo install and other commands print it: relative to the data folder first
        rooted = (paths.root / want).resolve()
        full = rooted if any(_same(rooted.parent, home) for home in homes) else (Path.cwd() / want).resolve()
    if not any(_same(full.parent, home) for home in homes):
        raise outside
    return full.name, full


def _find_pending(paths: DataPaths, cfg, ref: str) -> Pending:
    name, full = _inbox_ref(paths, cfg, ref)
    for p in pending(paths, cfg):
        if p.path.name == name and (full is None or _same(full, p.path.resolve())):
            return p
    want = Path(name)
    if (paths.inbox_done / want.name).exists():
        raise UsageError(f"{clean(want.name, 120)} was taken in already; it is kept in inbox/done/.",
                         "Find its idea with `brutal-scholar idea list`.")
    raise NotFound(f"{clean(str(ref), 160)} is not a seed waiting in the inbox or the drop folder.",
                   "List the waiting seeds with `brutal-scholar idea inbox`.")


def _move_to_done(paths: DataPaths, src: Path) -> Path:
    paths.inbox_done.mkdir(parents=True, exist_ok=True)
    dest, n = paths.inbox_done / src.name, 2
    while dest.exists():
        dest, n = paths.inbox_done / f"{src.stem}-{n}{src.suffix}", n + 1
    shutil.move(str(src), str(dest))
    return dest


def _claim_folder(paths: DataPaths) -> tuple[str, Path]:
    paths.ideas.mkdir(parents=True, exist_ok=True)
    for _ in range(64):
        idea_id = next_id(paths.ideas, "idea")
        folder = paths.ideas / idea_id
        try:
            folder.mkdir()
            return idea_id, folder
        except FileExistsError:
            continue
    raise BSError("No free idea id could be claimed.", "Try the intake again.", code="IDEAS_BUSY")


def intake(paths: DataPaths, cfg, *, ref: str | None = None, text: str | None = None, mode: str = "full",
           now: datetime) -> dict:
    """Create idea-NNNN from an inbox or drop file (moved to inbox/done/) or from text.

    seed.md gets the seed's text exactly as captured. The inbox file's front matter is not part of
    the seed: its capture time and channel become `captured` and `captured_via` in idea.md."""
    if (ref is None) == (text is None):
        raise UsageError("Give either an inbox file or --text, not both and not neither.",
                         "For example `brutal-scholar idea intake <file>` or `brutal-scholar idea intake --text -`.")
    if mode not in MODES:
        raise UsageError(f"{clean(mode, 20)!r} is not a mode.", "Use full or quick.")
    moved = None
    if text is not None:
        if not text.strip():
            raise UsageError("The seed is empty.", "Pass the seed's text, or - to read it from standard input.")
        seed, via, captured = text.encode("utf-8", "replace"), "chat", now
        origin = "typed in with --text"
    else:
        found = _find_pending(paths, cfg, ref)
        if not found.seed.strip():
            raise UsageError(f"{found.path.name} holds no seed (it is empty).",
                             "Capture the idea again. The empty file is left where it is.")
        seed, via, captured = found.seed, found.via, found.captured
        moved = _move_to_done(paths, found.path)
        where = "the inbox" if found.source == "inbox" else "the drop folder"
        origin = f"taken in from {where} file {moved.name} (kept in inbox/done/)"
        source_path = found.path
    folder = None
    try:
        idea_id, folder = _claim_folder(paths)
        _write_bytes_atomic(folder / "seed.md", seed)
        meta = {"id": idea_id, "state": "seed", "mode": mode, "created": stamp(now), "updated": stamp(now),
                "captured": stamp_exact(captured), "captured_via": via, "projects": [], "revisit": None,
                "drop_reason": None, "stages": {}, "calls": {}}
        write_record(folder / "idea.md", meta, add_note("", now, origin + "."))
    except BaseException:
        if moved is not None:
            try:
                shutil.move(str(moved), str(source_path))
            except OSError:
                pass
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)    # only what this call made; the seed is back in place
        raise
    idea = load(paths, idea_id)
    return {**summary(idea), "folder": shown(folder), "seed_path": shown(folder / "seed.md"),
            "moved_to": shown(moved) if moved else None, "next": "intake", "skill": SKILLS["intake"]}


# -- set: the lifecycle ---------------------------------------------------------------------------
def _move_fix(idea_id: str, state: str) -> str:
    allowed = MOVES[state]
    reopen = f" Reopen it with `brutal-scholar idea set {idea_id} --state seed`." if "seed" in allowed else ""
    return f"From {state} it can move to: {', '.join(allowed)}.{reopen}"


def set_fields(paths: DataPaths, idea: Idea, *, state=None, revisit=None, reason=None, project=None, mode=None,
               note=None, redo_stages: Iterable[str] = (), now: datetime, warn: Warn = _quiet) -> dict:
    redo_stages = [s for s in (redo_stages or []) if s]
    if all(v is None for v in (state, revisit, reason, project, mode, note)) and not redo_stages:
        raise UsageError("Nothing to change.",
                         "Pass --state, --revisit, --reason, --project, --mode, --note or --redo.")
    today = local_day(now)
    current = idea.state
    target = state or current
    m = idea.meta
    if state is not None and state not in STATES:
        raise UsageError(f"{clean(state, 20)!r} is not a state.", "States: " + ", ".join(STATES) + ".")
    if state and state != current and state not in MOVES[current]:
        raise UsageError(f"{idea.id} is {current}; it cannot move to {state}.", _move_fix(idea.id, current))
    day = None
    if revisit is not None:
        if target != "parked":
            raise UsageError("--revisit is the date to come back to a parked idea.",
                             f"Park it: `brutal-scholar idea set {idea.id} --state parked --revisit {clean(revisit, 20)}`.")
        day = strict_day(revisit, "--revisit")
        if day < today:
            warn(f"The revisit date {day.isoformat()} has passed; the idea shows as due in the next morning brief.")
    if target == "parked" and day is None and not (current == "parked" and m["revisit"]):
        raise UsageError("Parking needs a date to revisit the idea.", "Add --revisit YYYY-MM-DD.")
    if reason is not None:
        if target != "dropped":
            raise UsageError("--reason says why an idea was dropped.",
                             f'Drop it: `brutal-scholar idea set {idea.id} --state dropped --reason "<why>"`.')
        if not reason.strip():
            raise UsageError("The reason is empty.", 'Say why, and what evidence ended it: --reason "<why>".')
    if target == "dropped" and not (reason and reason.strip()) and not (current == "dropped" and m["drop_reason"]):
        raise UsageError("Dropping needs the reason.", 'Add --reason "<why, and the evidence that ended it>".')
    if project is not None:
        project = project.strip()
        if not _PROJECT.match(project):
            raise UsageError(f"{clean(project, 60)!r} is not a project slug.",
                             "Use the project's slug as `brutal-scholar project list` shows it (letters, digits, "
                             "dashes; at most 48 characters).")
    if target == "promoted" and not project and not m["projects"]:
        raise UsageError("Promoting needs the project the idea becomes.",
                         "Create it with `brutal-scholar project new <slug> --title <title>`, link it with "
                         f"`brutal-scholar project link <slug> --idea {idea.id}`, then add --project <slug>.")
    if note is not None and not note.strip():
        raise UsageError("The note is empty.", "Give the note's text.")
    if mode is not None and mode not in MODES:
        raise UsageError(f"{clean(mode, 20)!r} is not a mode.", "Use full or quick.")
    for stage in redo_stages:
        if stage not in STAGES:
            raise UsageError(f"{clean(stage, 40)!r} is not a stage.", "Stages: " + ", ".join(STAGES) + ".")

    lines, out = [], {}
    if project and project not in m["projects"]:
        m["projects"].append(project)
        lines.append(f"linked to project {project}.")
        if not (paths.projects / project / "project.md").is_file():
            warn(f"There is no project record {project} yet. Create it with `brutal-scholar project new {project} "
                 "--title <title>`.")
    if state and state != current:
        line = f"state {current} -> {state}"
        if current == "parked" and m["revisit"]:
            line += f" (it was parked until {m['revisit']})"
        if current == "dropped" and m["drop_reason"]:
            line += f" (it was dropped because: {m['drop_reason']})"
        if current in ("parked", "dropped"):
            m["revisit"] = None
            m["drop_reason"] = None
        m["state"] = state
        lines.append(line + ".")
    if day is not None:
        m["revisit"] = day.isoformat()
        lines.append(f"revisit on {day.isoformat()}.")
    if target == "dropped" and reason and reason.strip():
        m["drop_reason"] = reason.strip()
        lines.append(f"dropped because: {reason.strip()}")
    if mode and mode != m["mode"]:
        lines.append(f"mode {m['mode']} -> {mode}.")
        m["mode"] = mode
    redone = []
    for stage in redo_stages:
        done = redo(idea, stage, now)
        redone.append(done)
        kept = (f"set aside {', '.join(done['set_aside'])} in {done['into_name']}." if done["set_aside"]
                else "no files to set aside.")
        if done["calls"]:
            kept += f" The cleared stages had used {calls_line(done['calls'])}."
        lines.append(f"redo from {stage}: {kept}")
    if note is not None:
        lines.append(note.strip())
    for line in lines:
        idea.body = add_note(idea.body, now, line)
    save(idea, now)
    if redone:
        out["redo"] = redone
    return {**summary(idea), **out, "changed": lines}


# -- similar: local embeddings of every idea ------------------------------------------------------
def cleaned_section(folder: Path) -> str:
    """The text under `## Cleaned seed` in intake.md, or nothing."""
    try:
        text = read_text(folder / "intake.md")
    except (OSError, UnicodeError):
        return ""
    try:
        _, text = split_front_matter(text)
    except BadRecord:
        pass
    m = re.search(rf"(?im)^#{{1,6}}[ \t]*{re.escape(CLEANED_HEADING)}[ \t]*:?[ \t]*$", text)
    if not m:
        return ""
    rest = text[m.end():]
    end = re.search(r"(?m)^#{1,6}[ \t]", rest)
    return (rest[:end.start()] if end else rest).strip()


def embed_text(idea: Idea) -> str:
    return (idea.seed_text().strip() + "\n\n" + cleaned_section(idea.folder)).strip()[:SIMILAR_TEXT_MAX]


def _cache_path(paths: DataPaths) -> Path:
    return paths.cache / "ideas.npz"


def _load_cache(path: Path, fingerprint: str) -> dict:
    import numpy as np
    try:
        with np.load(path, allow_pickle=False) as z:
            if str(z["fingerprint"]) != fingerprint:
                return {}
            vectors = np.asarray(z["vectors"], dtype=np.float32)
            return {str(i): (str(h), vectors[n]) for n, (i, h) in enumerate(zip(z["ids"], z["hashes"]))}
    except Exception:            # missing, half-written or from another numpy: rebuilt from the files
        return {}


def _save_cache(path: Path, fingerprint: str, ids: list, hashes: list, vectors) -> None:
    import numpy as np
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            np.savez(fh, fingerprint=np.array(fingerprint), ids=np.array(ids, dtype=str),
                     hashes=np.array(hashes, dtype=str), vectors=np.asarray(vectors, dtype=np.float32))
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _waiting_seeds(paths: DataPaths, cfg, warn: Warn) -> dict[str, tuple[Pending, str]]:
    """Seeds still waiting in the inbox or the drop folder, keyed `inbox:<file>` or `drop:<file>`,
    with their text. Read only: nothing is moved, and an empty seed is left out."""
    out = {}
    for p in pending(paths, cfg, warn):
        seed = p.seed.decode("utf-8", "replace").lstrip("﻿").strip()[:SIMILAR_TEXT_MAX]
        if seed:
            out[f"{p.source}:{p.path.name}"] = (p, seed)
    return out


def similar(paths: DataPaths, cfg, *, ref: str | None = None, text: str | None = None, k: int = 5,
            warn: Warn = _quiet) -> dict:
    """Ideas close to one idea (or to a text), dropped and parked ones included, and the seeds still
    waiting in the inbox and the drop folder (`kind: "inbox"`; their text only, no file is moved)."""
    if k < 1:
        raise UsageError("-k must be at least 1.", "For example -k 5.")
    query_id = None
    if ref is not None:
        query_id = load(paths, ref).id
    elif text is None or not text.strip():
        raise UsageError("Nothing to compare.", "Give an idea id, or - with the text on standard input.")
    ideas = {i.id: i for i in iter_ideas(paths, warn)}
    texts = {i: embed_text(idea) for i, idea in ideas.items()}
    texts = {i: t for i, t in texts.items() if t}
    if query_id is not None and query_id not in texts:
        raise BSError(f"{query_id} has no seed text to compare.", f"Check {query_id}/seed.md.", code="NO_SEED")
    waiting = _waiting_seeds(paths, cfg, warn)
    texts.update({key: seed for key, (_p, seed) in waiting.items()})
    others = [i for i in texts if i != query_id]
    out = {"query": query_id or "-", "k": k, "results": [], "compared": len(others),
           "compared_inbox": len(waiting), "embedded": 0, "from_cache": 0, "embedder": None}
    if not others:
        return out                               # nothing to compare: the model is not even loaded
    import numpy as np
    from .embed import get_embedder
    embedder = get_embedder(configured_threads=getattr(cfg, "embed_threads", None))
    fingerprint = embedder.fingerprint
    cache_file = _cache_path(paths)
    cache = _load_cache(cache_file, fingerprint)
    ids = sorted((i for i in texts if i in ideas), key=_id_number) + list(waiting)   # ideas, then capture order
    rank = {i: n for n, i in enumerate(ids)}
    hashes = {i: hashlib.sha1(texts[i].encode("utf-8", "replace")).hexdigest() for i in ids}
    missing = [i for i in ids if cache.get(i, ("",))[0] != hashes[i]]
    fresh = dict(zip(missing, embedder.docs([texts[i] for i in missing]))) if missing else {}
    matrix = np.stack([fresh[i] if i in fresh else cache[i][1] for i in ids]).astype(np.float32)
    if missing or set(cache) != set(ids):
        _save_cache(cache_file, fingerprint, ids, [hashes[i] for i in ids], matrix)
    q = matrix[ids.index(query_id)] if query_id else embedder.docs([text.strip()[:SIMILAR_TEXT_MAX]])[0]
    scores = matrix @ np.asarray(q, dtype=np.float32)
    ranked = sorted(((float(scores[n]), i) for n, i in enumerate(ids) if i != query_id),
                    key=lambda x: (-x[0], rank[x[1]]))[:k]
    for score, i in ranked:
        if i in waiting:
            p, seed = waiting[i]
            out["results"].append({"kind": "inbox", "file": p.path.name, "path": shown(p.path),
                                   "source": p.source, "captured": iso(p.captured), "via": p.via,
                                   "score": round(score, 4), "gist": gist(seed)})
            continue
        idea = ideas[i]
        item = {"kind": "idea", "id": i, "state": idea.state, "score": round(score, 4),
                "gist": gist(idea.seed_text()), "projects": [clean(p, 80) for p in idea.meta["projects"]]}
        if idea.state == "dropped":
            item["drop_reason"] = clean(idea.meta["drop_reason"], 600) or None
        if idea.state == "parked":
            item["revisit"] = idea.meta["revisit"]
        out["results"].append(item)
    out.update(embedded=len(missing), from_cache=len(ids) - len(missing),
               embedder="fake" if fingerprint.startswith("fake") else "fastembed")
    return out


# -- vocab: terms from the researcher's own papers and references ----------------------------------
_STOP = frozenset("""
a an the of for and or nor but if then than so as at by in on to from into onto over under with without via
per within across between among through during before after above below up down out off about against
is are was were be been being am do does did done has have had having can could may might will would shall
should must it its this that these those there here which who whom whose what when where how why whether
we our us they their them he she his her i my me you your not no yes all any some each every both either
neither more most less least many much few other others another such same own very just only even still
yet also too again further once while until because since though although however thus hence therefore
""".split())
_GENERIC = frozenset("""
paper papers work works study studies approach approaches method methods methodology result results
show shows shown showed propose proposes proposed proposing present presents presented introduce
introduces introduced new novel using use used uses based well first second third existing recent recently
different various several significant significantly improve improves improved improvement improvements
performance demonstrate demonstrates demonstrated achieve achieves achieved outperform outperforms
outperforming experiment experiments experimental evaluate evaluated evaluation evaluations task tasks
art previous prior current key main overall general generally particular particularly specific
specifically effective effectively efficient efficiently simple simply able including include includes
provide provides provided allow allows allowed enable enables enabled make makes made given give gives
one two three four five like often usually typically commonly widely way ways furthermore moreover
""".split())
_WORD = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*$")
_CLAUSE = re.compile(r"[.,;:!?()\[\]{}\"“”|/]+|\s[-–—]+\s|[–—]")
_ROMAN = re.compile(r"^[IVXLCDM]+$")


def _is_acronym(word: str) -> bool:
    if not 2 <= len(word) <= 15 or _ROMAN.match(word) or word.lower() in _STOP:
        return False
    return any(sum(c.isupper() for c in part) >= 2 for part in word.split("-"))


def _acronym_key(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and word[:-1].isupper():
        return word[:-1]                                  # CNNs -> CNN
    return word


def _shouting(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) > 12 and sum(c.isupper() for c in letters) / len(letters) > 0.7


def _runs(text: str) -> Iterator[list[str]]:
    """Runs of content words: broken at punctuation, numbers, stop words and generic research words."""
    for clause in _CLAUSE.split(text):
        run: list[str] = []
        for raw in clause.split():
            word = re.sub(r"['’]s$", "", raw.strip("'‘’`*_#<>=+~"))
            low = word.lower()
            if len(word) < 2 or not _WORD.match(word) or low in _STOP or low in _GENERIC:
                if run:
                    yield run
                run = []
                continue
            run.append(word)
        if run:
            yield run


def vocab(paths: DataPaths, n: int = 300) -> dict:
    """Multi-word terms and acronyms from the titles and abstracts of own papers, drafts and references."""
    from .store import Store
    if n < 0:
        raise UsageError("-n cannot be negative.", "For example -n 300.")
    phrase_count, phrase_df, titled = Counter(), Counter(), set()
    phrase_forms: dict[str, Counter] = defaultdict(Counter)
    acr_count, acr_df = Counter(), Counter()
    acr_forms: dict[str, Counter] = defaultdict(Counter)
    read = 0
    for entry in Store(paths).iter_entries():
        if entry.kind not in VOCAB_KINDS:
            continue
        read += 1
        seen_p, seen_a = set(), set()
        for text, is_title in ((entry.title or "", True), (entry.abstract or "", False)):
            if not text.strip():
                continue
            loud = _shouting(text)
            for run in _runs(text):
                forms = []
                for word in run:
                    if not loud and _is_acronym(word):
                        key = _acronym_key(word)
                        acr_count[key.lower()] += 1
                        acr_forms[key.lower()][key] += 1
                        seen_a.add(key.lower())
                        forms.append(word)
                    else:
                        forms.append(word.lower())
                keys = [w.lower() for w in run]
                for size in (2, 3, 4):
                    for i in range(len(run) - size + 1):
                        key = " ".join(keys[i:i + size])
                        phrase_count[key] += 1
                        phrase_forms[key][" ".join(forms[i:i + size])] += 1
                        seen_p.add(key)
                        if is_title:
                            titled.add(key)
        phrase_df.update(seen_p)
        acr_df.update(seen_a)
    subsumed = set()
    for key, count in phrase_count.items():      # "large language" always inside "large language models"
        words = key.split()
        if len(words) > 2:
            for part in (" ".join(words[:-1]), " ".join(words[1:])):
                if phrase_count.get(part) == count:
                    subsumed.add(part)
    terms = [{"term": clean(phrase_forms[k].most_common(1)[0][0], 120), "kind": "phrase", "entries": phrase_df[k],
              "count": c} for k, c in phrase_count.items()
             if k not in subsumed and (phrase_df[k] >= 2 or k in titled)]
    terms += [{"term": clean(acr_forms[k].most_common(1)[0][0], 40), "kind": "acronym", "entries": acr_df[k],
               "count": c} for k, c in acr_count.items()]
    terms.sort(key=lambda t: (-t["entries"], -t["count"], t["term"].lower()))
    return {"terms": terms[:n], "total": len(terms), "entries_read": read, "kinds": list(VOCAB_KINDS)}


# -- queue: what waits, and today's budget ---------------------------------------------------------
def _runs_log(paths: DataPaths) -> list[dict]:
    import json
    try:
        lines = read_text(paths.idea_runs).splitlines()
    except (OSError, UnicodeError):
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def runs_today(paths: DataPaths, today: date) -> dict:
    full = quick = 0
    for row in _runs_log(paths):
        t = parse_time(row.get("at"))
        if t is None or row.get("stage") != "intake" or local_day(t) != today:
            continue
        if row.get("mode") == "quick":
            quick += 1
        else:
            full += 1
    return {"full_runs_started": full, "quick_runs_started": quick}


def queue(paths: DataPaths, cfg, now: datetime, warn: Warn = _quiet) -> dict:
    """Seeds and ideas waiting for a run, in capture order, with today's runs against the budget."""
    today = local_day(now)
    waiting = []
    for p in pending(paths, cfg, warn):
        if not p.seed.strip():
            warn(f"{p.path.name} in the {p.source} is empty; it is not queued.")
            continue
        waiting.append({"kind": "inbox", "file": p.path.name, "path": shown(p.path), "source": p.source,
                        "captured": iso(p.captured), "via": p.via, "next": "take in with idea intake",
                        "starts_run": True, "_t": p.captured})
    for idea in iter_ideas(paths, warn):
        if idea.state in OUTCOMES:
            continue
        stage, stale = plan(idea.meta)
        if stage is None:
            continue
        t = parse_time(idea.meta["captured"]) or parse_time(idea.meta["created"]) or local_midnight(today)
        waiting.append({"kind": "idea", "id": idea.id, "state": idea.state, "mode": idea.mode,
                        "captured": iso(t), "next": stage, "stale": stale, "skill": SKILLS[stage],
                        "starts_run": "intake" not in idea.stages, "_t": t})
    waiting.sort(key=lambda w: (w["_t"], w["kind"] != "idea", w.get("id") or w.get("file")))
    for w in waiting:
        del w["_t"]
    budget = max(0, int(getattr(cfg, "idea_daily_runs", 0) or 0))
    counts = runs_today(paths, today)
    left = max(0, budget - counts["full_runs_started"])
    return {"date": today.isoformat(), "waiting": waiting,
            "today": {**counts, "budget": budget, "left": left},
            "may_start_full_run": left > 0, "next": waiting[0] if waiting else None}


# -- morning: the facts for the morning brief, from files only ----------------------------------------
def _last_brief(paths: DataPaths, day: date) -> Path | None:
    best = None
    try:
        children = list(paths.briefs.iterdir())
    except OSError:
        return None
    for child in children:
        m = _MORNING.match(child.name)
        d = parse_day(m.group(1)) if m else None
        if d is not None and d < day and child.is_file() and (best is None or d > best[0]):
            best = (d, child)
    return best[1] if best else None


def _deadlines(paths: DataPaths, day: date, warn: Warn) -> list[dict]:
    try:
        data = read_json(paths.watch_list, default=None)
    except (ValueError, OSError, UnicodeError):
        warn("venues/watch.json could not be read; no deadlines are listed. Rebuild it with "
             "`brutal-scholar venue watch list`.")
        return []
    if data is None:
        return []
    venues = data.get("venues") if isinstance(data, dict) else None
    if not isinstance(venues, list):
        warn("venues/watch.json has no list of venues; no deadlines are listed.")
        return []
    out = []
    for v in venues:
        if not isinstance(v, dict) or not isinstance(v.get("dates"), dict):
            continue
        for name, value in v["dates"].items():
            d = parse_day(value)
            if d is None:
                continue
            left = (d - day).days
            if 0 <= left <= DEADLINE_DAYS:
                out.append({"key": clean(str(v.get("key") or ""), 60), "year": v.get("year"),
                            "title": clean(str(v.get("title") or ""), 200), "date_name": clean(str(name), 40),
                            "date": d.isoformat(), "days_left": left, "link": clean(str(v.get("link") or ""), 300)})
    out.sort(key=lambda x: (x["date"], x["key"], x["date_name"]))
    return out


def morning(paths: DataPaths, cfg, day: date, now: datetime, warn: Warn = _quiet) -> dict:
    """Ideas whose stages finished since the last morning brief, deadlines within 14 days,
    parked ideas due, and leads added since the last brief. Reads files only."""
    from .store import Store
    last = _last_brief(paths, day)
    if last is not None:
        since = datetime.fromtimestamp(last.stat().st_mtime, timezone.utc)
    else:
        since = local_midnight(day - timedelta(days=1))
    until = local_midnight(day + timedelta(days=1))

    def within(value) -> bool:
        t = parse_time(value)
        return t is not None and since < t <= until

    finished, parked_due, seeds_waiting = [], [], 0
    for idea in iter_ideas(paths, warn):
        done = [s for s in STAGES if within(idea.stages.get(s))]
        if done:
            stage, _ = plan(idea.meta)
            finished.append({"id": idea.id, "state": idea.state, "mode": idea.mode, "stages": done,
                             "brief_ready": "brief" in done, "next": None if idea.state in HELD else stage,
                             "folder": shown(idea.folder)})
        if idea.state == "parked":
            r = parse_day(idea.meta["revisit"])
            if r is not None and r <= day:
                parked_due.append({"id": idea.id, "revisit": r.isoformat(), "days_overdue": (day - r).days,
                                   "gist": gist(idea.seed_text())})
        elif idea.state not in OUTCOMES and plan(idea.meta)[0] is not None:
            seeds_waiting += 1
    seeds_waiting += sum(1 for p in pending(paths, cfg) if p.seed.strip())
    leads = []
    for entry in Store(paths).iter_entries():
        if entry.kind == "lead" and within(entry.created):
            s = entry.summary()
            leads.append({"id": s["id"], "title": s["title"], "year": s["year"], "venue": s["venue"],
                          "projects": s["projects"], "ideas": [clean(i, 40) for i in entry.ideas],
                          "created": entry.created})
    leads.sort(key=lambda x: (x["created"], x["id"]))
    return {"date": day.isoformat(), "since": iso(since), "until": iso(until),
            "last_brief": shown(last) if last else None,
            "brief_path": shown(paths.briefs / f"morning-{day.isoformat()}.md"),
            "finished": finished, "deadlines": _deadlines(paths, day, warn), "parked_due": parked_due,
            "new_leads": leads, "seeds_waiting": seeds_waiting, "notify": f"morning brief ready: {day.isoformat()}"}
