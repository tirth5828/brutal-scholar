"""Project records. WORKSTREAM F owns this file.

projects/<slug>/project.md     front matter (below) + the researcher's notes as the body

    id, title, stage, venues: [{key, year, track}], deadline, folders, drafts, ideas,
    team, pin (int or null), waiting_on_me: [str], blockers: [str], created, updated

Also here, because the board and the schedule both need them: the clock (`today`,
replaced in tests), local dates as YYYY-MM-DD, the watch list (`venues/watch.json`,
written by the venue workstream), idea front matter (`id` and `state` only, the body
is never read) and review folders (names only, never their contents).
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

from .errors import NotFound, UsageError
from .fsutil import read_text
from .paths import DataPaths
from .records import BadRecord, read_record, slug as make_slug, write_record

STAGES = ("idea", "planning", "experiments", "writing", "submitted", "revision", "camera-ready", "done", "paused")
IDEA_STATES = ("seed", "researched", "forged", "promoted", "parked", "dropped")
REVIEW_STAGES = ("integrity", "claims-ledger", "venue-check", "rubric", "novelty", "issues", "language",
                 "scorecard", "salvage", "report")
DEADLINE_KINDS = ("abstract", "paper", "rebuttal", "camera_ready")      # dates the researcher must meet
WATCH_KINDS = DEADLINE_KINDS + ("notification", "conference_start", "conference_end")
SLUG_MAX = 40
ITEM_MAX = 200

IDEA_ID = re.compile(r"(?i)\bidea-\d+\b")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")          # a project slug becomes a folder name: checked with fullmatch
_IDEA_DIR = re.compile(r"idea-[0-9]+")
_REVIEW_DIR = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-[0-9]+)?")
_SUBMISSION_DIR = re.compile(r"submission-[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-[0-9]+)?")
VENUE_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")      # checked with fullmatch, at the command and at load
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")  # a track: one word, no spaces


# -- the clock (tests replace `today`) --------------------------------------------
def today() -> date:
    """The local date. Tests pin it with monkeypatch.setattr(projects, "today", ...)."""
    return date.today()


def parse_day(value, flag: str = "date") -> date:
    """A local date from YYYY-MM-DD text, a date or a datetime; a UsageError naming the flag otherwise."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            return date.fromisoformat(text)
    except ValueError:
        pass
    raise UsageError(f"{flag} needs a date as YYYY-MM-DD, not {text[:40]!r}.", f"Give {flag} like 2027-01-15.")


def day_or_none(value) -> date | None:
    """A date from a record field, or None when it is absent or unreadable (records can be edited by hand)."""
    if value in (None, ""):
        return None
    if isinstance(value, str) and re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ]", value):
        value = value[:10]                     # a timestamp: its date
    try:
        return parse_day(value)
    except UsageError:
        return None


def iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


# -- idea ids in free text ------------------------------------------------------------
def guard(text, limit: int = ITEM_MAX) -> str:
    """Free text for the board: cleaned; replaced by its idea ids and the words "idea item" when it names an idea."""
    from .safety import clean
    text = clean(str(text or ""), limit)
    ids = IDEA_ID.findall(text)
    if ids:
        seen = list(dict.fromkeys(i.lower() for i in ids))
        return ", ".join(seen) + " idea item"
    return text


# -- paths ----------------------------------------------------------------------------
def project_dir(paths: DataPaths, slug: str) -> Path:
    return paths.projects / slug


def project_file(paths: DataPaths, slug: str) -> Path:
    return paths.projects / slug / "project.md"


def normalize_slug(text: str) -> str:
    return make_slug(text, SLUG_MAX)


def check_slug(text) -> str:
    """`text` when it is a valid slug (lower case ASCII letters, digits and dashes, at most 40); a UsageError otherwise.

    A slug becomes a folder name, so it is checked before any path is built from it.
    """
    value = str(text or "")
    if SLUG.fullmatch(value):
        return value
    hint = normalize_slug(value)
    raise UsageError(f"{value[:60]!r} is not a project slug.",
                     f"Use lower case letters, digits and dashes, at most 40 characters, e.g. {hint}.")


def check_local_path(value, flag: str = "the path") -> str:
    """The path text, unless it is a UNC path (\\\\host\\... or //host/...).

    On Windows even a stat of a UNC path can send the user's NTLM hash to that host,
    so such a path is refused before anything touches the file system.
    """
    text = str(value or "").strip()
    if text.replace("\\", "/").startswith("//"):
        raise UsageError(f"{flag} is a network (UNC) path, which is not allowed.",
                         "Give a path on this machine, such as C:/Users/me/results.")
    return text


def find_slug(paths: DataPaths, ref: str) -> str:
    """`ref` when a project by that slug exists. UsageError for a malformed slug, NotFound with the known slugs otherwise."""
    ref = check_slug(str(ref or "").strip())
    known = list_slugs(paths)
    if ref in known:
        return ref
    raise NotFound(f"No project named {ref!r}.",
                   ("Projects: " + ", ".join(known) + ".") if known
                   else "Create one with `brutal-scholar project new <slug> --title \"...\"`.")


def list_slugs(paths: DataPaths, warn=None) -> list[str]:
    """Folders under projects/ that hold a project.md and whose names are valid slugs."""
    try:
        found = sorted(p.name for p in paths.projects.iterdir() if (p / "project.md").is_file())
    except OSError:
        return []
    good = [n for n in found if SLUG.fullmatch(n)]
    if warn:
        for n in found:
            if n not in good:
                warn(f"projects/{n[:60]} was skipped: its folder name is not a project slug.")
    return good


# -- reading and writing --------------------------------------------------------------
def _as_list(value) -> list:
    if value in (None, ""):
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _venues(value, warn=None, where: str = "") -> list[dict]:
    """Venues with a valid key (lower case letters, digits and dashes); any other is dropped with a warning."""
    out = []
    for v in _as_list(value):
        if isinstance(v, dict) and v.get("key"):
            key = str(v["key"]).strip().lower()
            if not VENUE_KEY.fullmatch(key):
                if warn:
                    warn(f"{where}a venue whose key is not a venue key was left out.")
                continue
            year = v.get("year")
            try:
                year = int(year) if year not in (None, "") else None
            except (TypeError, ValueError):
                year = None
            track = str(v.get("track") or "").strip()
            out.append({"key": key, "year": year, "track": track if TOKEN.fullmatch(track) else None})
        elif isinstance(v, str) and v.strip():
            try:
                out.append(parse_venue(v))
            except UsageError:
                if warn:
                    warn(f"{where}a venue that does not read as KEY:YEAR was left out.")
    return out


def _pin(value) -> int | None:
    if value in (None, "", "none"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalize(meta: dict, slug: str, warn=None) -> dict:
    """The record's fields with their types fixed, whatever a hand edit left behind."""
    stage = str(meta.get("stage") or "planning").strip().lower()
    return {
        "id": slug,
        "title": str(meta.get("title") or slug),
        "stage": stage if stage in STAGES else "planning",
        "venues": _venues(meta.get("venues"), warn, f"projects/{slug}: "),
        "deadline": iso(day_or_none(meta.get("deadline"))),
        "folders": [str(x) for x in _as_list(meta.get("folders"))],
        "drafts": [str(x) for x in _as_list(meta.get("drafts"))],
        "ideas": [str(x).strip().lower() for x in _as_list(meta.get("ideas")) if str(x).strip()],
        "team": (str(meta["team"]) if meta.get("team") not in (None, "") else None),
        "pin": _pin(meta.get("pin")),
        "waiting_on_me": [str(x) for x in _as_list(meta.get("waiting_on_me")) if str(x).strip()],
        "blockers": [str(x) for x in _as_list(meta.get("blockers")) if str(x).strip()],
        "created": iso(day_or_none(meta.get("created"))),
        "updated": iso(day_or_none(meta.get("updated"))),
    }


def load(paths: DataPaths, ref: str, warn=None) -> tuple[dict, str]:
    """(normalized meta, notes body) of one project."""
    slug = find_slug(paths, ref)
    meta, body = read_record(project_file(paths, slug))
    out = normalize(meta, slug, warn)
    out["_extra"] = {k: v for k, v in meta.items() if k not in out}     # fields a newer version wrote: kept
    return out, body


def save(paths: DataPaths, meta: dict, body: str) -> None:
    meta = dict(meta)
    extra = meta.pop("_extra", {}) or {}
    meta["updated"] = today().isoformat()
    write_record(project_file(paths, meta["id"]), {**meta, **extra}, body)


def load_all(paths: DataPaths, warn=None) -> list[dict]:
    """Every readable project; an unreadable record is skipped with a warning naming its folder."""
    out = []
    for name in list_slugs(paths, warn):
        try:
            meta, _ = read_record(project_file(paths, name))
            out.append(normalize(meta, name, warn))
        except (BadRecord, OSError, UnicodeError) as exc:
            if warn:
                warn(f"projects/{name}/project.md was skipped: {getattr(exc, 'message', exc)}")
    return out


def parse_venue(text: str) -> dict:
    """KEY:YEAR or KEY:YEAR:TRACK (a year is optional: KEY alone)."""
    parts = [p.strip() for p in str(text or "").split(":")]
    key = parts[0].lower()
    if not VENUE_KEY.fullmatch(key):
        raise UsageError(f"{text[:60]!r} is not a venue.", "Give --venue as KEY:YEAR, e.g. iclr:2027.")
    year = None
    if len(parts) > 1 and parts[1]:
        if not re.fullmatch(r"[0-9]{4}", parts[1]):
            raise UsageError(f"{text[:60]!r} has no four-digit year.", "Give --venue as KEY:YEAR, e.g. iclr:2027.")
        year = int(parts[1])
    track = (":".join(parts[2:]).strip() or None) if len(parts) > 2 else None
    if track and not TOKEN.fullmatch(track):
        raise UsageError(f"The track {track[:40]!r} is not one word.", "Give the track like main or datasets-benchmarks.")
    return {"key": key, "year": year, "track": track}


def create(paths: DataPaths, slug: str, *, title: str, venues=(), deadline=None, team=None, folders=(),
           stage: str = "planning") -> tuple[dict, list[str]]:
    """A new project. Returns (meta, warnings)."""
    warnings = []
    name = check_slug(str(slug or "").strip())
    if name in list_slugs(paths):
        raise UsageError(f"A project named {name!r} already exists.",
                         f"Change it with `brutal-scholar project set {name} ...`, or pick another slug.")
    title = " ".join(str(title or "").split())
    if not title:
        raise UsageError("The project needs a title.", "Give --title \"...\".")
    if stage not in STAGES:
        raise UsageError(f"{stage!r} is not a stage.", f"Use one of: {', '.join(STAGES)}.")
    stamp = today().isoformat()
    meta = {
        "id": name, "title": title, "stage": stage,
        "venues": [parse_venue(v) for v in venues],
        "deadline": iso(parse_day(deadline, "--deadline")) if deadline else None,
        "folders": [], "drafts": [], "ideas": [],
        "team": (str(team).strip() or None) if team else None,
        "pin": None, "waiting_on_me": [], "blockers": [],
        "created": stamp, "updated": stamp,
    }
    for folder in folders:
        meta["folders"], _, note = _add_path(meta["folders"], folder, "--folder")
        warnings += note
    write_record(project_file(paths, name), meta, "")
    return meta, warnings


def _shown(path: Path) -> str:
    return str(path).replace("\\", "/")


def _add_path(items: list[str], value: str, flag: str = "the path") -> tuple[list[str], str, list[str]]:
    """(items with the path added once, the path as stored, notes). An existing path is stored absolute."""
    raw = check_local_path(value, flag)
    if not raw:
        raise UsageError("The path is empty.", "Give a file or folder path.")
    p = Path(raw).expanduser()
    notes = []
    if p.exists():
        text = _shown(p.resolve())
    else:
        text = _shown(p)
        notes.append(f"{raw[:120]} does not exist yet; it is recorded as given.")
    if text.casefold() not in {i.casefold() for i in items}:
        items = items + [text]
    return items, text, notes


def _match_item(items: list[str], value: str) -> int | None:
    """The index of the item `value` names: its text (any case and spacing) or its 1-based number."""
    want = " ".join(str(value).split()).casefold()
    for i, item in enumerate(items):
        if " ".join(item.split()).casefold() == want:
            return i
    m = re.fullmatch(r"#?(\d+)", want)
    if m and 1 <= int(m.group(1)) <= len(items):
        return int(m.group(1)) - 1
    return None


def update(paths: DataPaths, ref: str, *, stage=None, deadline=None, pin=None, wait=(), unwait=(), block=(),
           unblock=()) -> tuple[dict, list[str]]:
    """Change a project's fields. Returns (meta, changes)."""
    meta, body = load(paths, ref)
    changes = []
    if stage is not None:
        if stage not in STAGES:
            raise UsageError(f"{stage!r} is not a stage.", f"Use one of: {', '.join(STAGES)}.")
        meta["stage"] = stage
        changes.append(f"stage {stage}")
    if deadline is not None:
        if str(deadline).strip().lower() in ("none", ""):
            meta["deadline"] = None
            changes.append("deadline cleared")
        else:
            meta["deadline"] = iso(parse_day(deadline, "--deadline"))
            changes.append(f"deadline {meta['deadline']}")
    if pin is not None:
        text = str(pin).strip().lower()
        if text in ("none", ""):
            meta["pin"] = None
            changes.append("unpinned")
        else:
            if not re.fullmatch(r"\d{1,4}", text):
                raise UsageError(f"--pin takes a whole number or none, not {text[:20]!r}.",
                                 "Use --pin 1 for the top of the board, --pin none to unpin.")
            meta["pin"] = int(text)
            changes.append(f"pin {meta['pin']}")
    for field, adds, removes, label in (("waiting_on_me", wait, unwait, "waiting"), ("blockers", block, unblock, "blocker")):
        items = list(meta[field])
        for value in adds:
            text = " ".join(str(value).split())
            if not text:
                raise UsageError(f"The {label} item is empty.", "Give the item's text.")
            if len(text) > ITEM_MAX:
                raise UsageError(f"The {label} item is longer than {ITEM_MAX} characters.", "Shorten it.")
            if text.casefold() not in {" ".join(i.split()).casefold() for i in items}:
                items.append(text)
                changes.append(f"{label} + {text}")
        for value in removes:
            i = _match_item(items, value)
            if i is None:
                listing = "; ".join(f"{n}. {t}" for n, t in enumerate(items, 1)) or "none"
                raise UsageError(f"No {label} item matches {str(value)[:60]!r}.",
                                 f"Give the item's text or its number. Current items: {listing}.")
            changes.append(f"{label} - {items.pop(i)}")
        meta[field] = items
    if not changes:
        if any(x is not None for x in (stage, deadline, pin)) or any((wait, unwait, block, unblock)):
            meta.pop("_extra", None)
            return meta, []                     # asked for what is already so: nothing to write
        raise UsageError("Nothing to change.", "Give --stage, --deadline, --pin, --wait, --unwait, --block or --unblock.")
    save(paths, meta, body)
    meta.pop("_extra", None)
    return meta, changes


def link(paths: DataPaths, ref: str, *, entry=None, idea=None, draft=None, folder=None) -> tuple[dict, dict, list[str]]:
    """Tie an entry, idea, draft or folder to a project. Returns (meta, what was linked, warnings)."""
    meta, body = load(paths, ref)
    notes: list[str] = []
    if entry:
        from .store import Store
        store = Store(paths)
        e = store.set_field(entry, "project", "+" + meta["id"])
        linked = {"kind": "entry", "entry": e.summary()}
        meta.pop("_extra", None)
        return meta, linked, notes            # membership lives in the entry's `projects`; the record is unchanged
    if idea:
        m = re.fullmatch(r"(?i)idea-([0-9]{1,9})", str(idea).strip())
        if not m:
            raise UsageError(f"{str(idea)[:40]!r} is not an idea id.", "Give it like idea-0042.")
        idea_id = f"idea-{int(m.group(1)):04d}"
        if not (paths.ideas / idea_id).is_dir():
            notes.append(f"There is no folder ideas/{idea_id} yet; the link is recorded anyway.")
        if idea_id not in meta["ideas"]:
            meta["ideas"].append(idea_id)
        linked = {"kind": "idea", "idea": idea_id}
    elif draft:
        meta["drafts"], stored, more = _add_path(meta["drafts"], draft, "--draft")
        notes += more
        linked = {"kind": "draft", "draft": stored, "review_key": draft_keys(stored)[0]}
    elif folder:
        meta["folders"], stored, more = _add_path(meta["folders"], folder, "--folder")
        notes += more
        linked = {"kind": "folder", "folder": stored}
    else:
        raise UsageError("Nothing to link.", "Give one of --entry, --idea, --draft or --folder.")
    save(paths, meta, body)
    meta.pop("_extra", None)
    return meta, linked, notes


def entries_in(paths: DataPaths, slug: str, warn=None) -> list[dict]:
    """Library entries whose `projects` name this project, as summaries."""
    try:
        if not paths.library.is_dir():
            return []
        from .store import Store
        want = slug.casefold()
        return [e.summary() for e in Store(paths).iter_entries() if want in {p.casefold() for p in e.projects}]
    except Exception as exc:                   # the board still builds when the library cannot be read
        if warn:
            warn(f"The library could not be read for project membership: {type(exc).__name__}.")
        return []


def entry_counts(paths: DataPaths, warn=None) -> dict[str, int]:
    """Project name (casefolded) -> how many library entries name it. One pass over the library."""
    counts: dict[str, int] = {}
    try:
        if not paths.library.is_dir():
            return counts
        from .store import Store
        for e in Store(paths).iter_entries():
            for p in {p.casefold() for p in e.projects}:
                counts[p] = counts.get(p, 0) + 1
    except Exception as exc:
        if warn:
            warn(f"The library could not be read for project membership: {type(exc).__name__}.")
    return counts


# -- drafts and their reviews (folder and file names only) ----------------------------------
def draft_keys(draft: str) -> list[str]:
    """The review-folder names a draft may have: records.slug of its file name, with and without the extension."""
    name = Path(str(draft).replace("\\", "/")).name
    stem = Path(name).stem
    keys = []
    for text in (name, stem):
        for limit in (40, SLUG_MAX):
            k = make_slug(text, limit)
            if k not in keys:
                keys.append(k)
    return keys


def reviews(paths: DataPaths) -> dict[str, dict]:
    """reviews/<draft>/<date>/: per draft, the number of reviews, the latest one's date and the latest stage present.

    Submission packages (reviews/<draft>/submission-<date>/) sit beside the reviews and are
    counted on their own. Only folder and file names are looked at; no file is opened.
    """
    out: dict[str, dict] = {}
    try:
        drafts = sorted(p for p in paths.reviews.iterdir() if p.is_dir())
    except OSError:
        return out
    for d in drafts:
        try:
            subs = [p for p in d.iterdir() if p.is_dir()]
        except OSError:
            continue
        runs = sorted((p for p in subs if _REVIEW_DIR.fullmatch(p.name)), key=lambda p: _review_sort(p.name))
        packages = sum(1 for p in subs if _SUBMISSION_DIR.fullmatch(p.name))
        if not runs and not packages:
            continue
        stages = []
        if runs:
            try:
                present = {f.name for f in runs[-1].iterdir() if f.is_file()}
            except OSError:
                present = set()
            stages = [s for s in REVIEW_STAGES if f"{s}.md" in present]
        out[d.name] = {"key": d.name, "reviews": len(runs), "latest_date": runs[-1].name[:10] if runs else None,
                       "latest_stage": stages[-1] if stages else None, "stages_done": len(stages),
                       "submissions": packages}
    return out


def _review_sort(name: str) -> tuple:
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:-(\d+))?", name)
    return (m.group(1), int(m.group(2) or 1)) if m else (name, 0)


# -- ideas: id and state only --------------------------------------------------------------
def idea_front(path: Path) -> dict:
    """`id` and `state` from an idea.md's front matter. Reads up to the closing fence and stops: the body is never read."""
    import yaml
    lines = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
            first = fh.readline()
            if first.lstrip("﻿").rstrip("\r\n").strip() != "---":
                return {}
            for _ in range(400):
                line = fh.readline()
                if not line or line.rstrip("\r\n").strip() == "---":
                    break
                lines.append(line.rstrip("\r\n"))
    except OSError:
        return {}
    try:
        meta = yaml.safe_load("\n".join(lines)) or {}
    except yaml.YAMLError:
        return {}
    if not isinstance(meta, dict):
        return {}
    return {"id": meta.get("id"), "state": meta.get("state")}


def ideas(paths: DataPaths) -> list[dict]:
    """Every idea as {id, state}. The id is the folder name; a state outside the known ones shows as "unknown"."""
    out = []
    try:
        folders = sorted(p for p in paths.ideas.iterdir() if p.is_dir() and _IDEA_DIR.fullmatch(p.name.lower()))
    except OSError:
        return out
    for folder in folders:
        front = idea_front(folder / "idea.md")
        state = str(front.get("state") or "").strip().lower()
        out.append({"id": folder.name.lower(), "state": state if state in IDEA_STATES else "unknown"})
    return out


# -- the watch list ---------------------------------------------------------------------------
def _url(value) -> str | None:
    text = str(value or "").strip()
    ok = re.fullmatch(r"(?i)https?://[^\s\"'<>]+", text) and len(text) <= 500 and not IDEA_ID.search(text)
    return text if ok else None


def watch_list(paths: DataPaths, warn=None) -> list[dict]:
    """venues/watch.json as clean rows: key, year, title, dates {kind: date}, link, sources (http(s) URLs only)."""
    from .safety import clean
    try:
        data = json.loads(read_text(paths.watch_list))
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError, ValueError) as exc:
        if warn:
            warn(f"venues/watch.json could not be read ({type(exc).__name__}); deadlines from it are left out.")
        return []
    rows = data.get("venues") if isinstance(data, dict) else data if isinstance(data, list) else None
    out = []
    for v in rows or []:
        if not isinstance(v, dict) or not v.get("key"):
            continue
        if not VENUE_KEY.fullmatch(str(v["key"]).strip().lower()):
            if warn:
                warn("venues/watch.json: a venue whose key is not a venue key was left out.")
            continue
        try:
            year = int(v.get("year")) if v.get("year") not in (None, "") else None
        except (TypeError, ValueError):
            year = None
        dates = {}
        for kind, value in (v.get("dates") or {}).items() if isinstance(v.get("dates"), dict) else []:
            d = day_or_none(value)
            if d and kind in WATCH_KINDS:
                dates[kind] = d
        sources = []
        for s in v.get("sources") or []:
            u = _url(s.get("url") or s.get("link")) if isinstance(s, dict) else _url(s)
            if u and u not in sources:
                sources.append(u)
        out.append({"key": str(v["key"]).strip().lower(), "year": year,
                    "title": guard(v.get("title") or "", 160) or None,
                    "dates": dates, "link": _url(v.get("link")), "sources": sources[:6]})
    return out


def venue_label(row: dict) -> str:
    """ICLR 2027: the key in capitals and the year, for messages and the board."""
    return f"{row['key'].upper()} {row['year']}" if row.get("year") else row["key"].upper()


def venue_matches(venue: dict, row: dict) -> bool:
    return venue["key"] == row["key"] and (venue.get("year") is None or venue["year"] == row["year"])


def next_deadline(project: dict, watch: list[dict], on: date) -> dict | None:
    """The earliest date on or after `on` among the project's own deadline and its venues' watch-list deadlines."""
    found = []
    own = day_or_none(project.get("deadline"))
    if own and own >= on:
        found.append({"date": own, "kind": "deadline", "source": "project", "venue": None})
    for venue in project.get("venues") or []:
        for row in watch:
            if venue_matches(venue, row):
                for kind in DEADLINE_KINDS:
                    d = row["dates"].get(kind)
                    if d and d >= on:
                        found.append({"date": d, "kind": kind, "source": "watch",
                                      "venue": venue_label(row)})
    if not found:
        return None
    best = min(found, key=lambda f: (f["date"], f["source"] != "project"))
    return {**best, "days": (best["date"] - on).days}


def view(meta: dict, *, body: str | None = None) -> dict:
    """A project as printed by the command (local only; the board builds its own, smaller view)."""
    out = {k: v for k, v in meta.items() if not k.startswith("_")}
    if body is not None:
        out["notes"] = body
    return out
