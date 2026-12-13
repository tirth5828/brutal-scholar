"""The submission package: everything a venue's submission asks for, in one file the researcher pastes from.

The researcher submits; this module never does. `start` makes a folder beside the
draft's reviews, the submission-package skill writes three inputs into it, `check`
validates them, and `build` turns them into package.md:

    reviews/<draft-slug>/submission-<YYYY-MM-DD>[-N]/
        submission.json     start: draft, venue, year, track, created, brief, overrides, built
        requirements.json   skill: [{id, kind, label, required, limit, source}]
        check.json          skill: the venue-check result, [{rule, status, hard, source}]
        fields.json         skill: [{id, value, status, note}]; a file's value is its path
        package.md          build: every requirement once, ready to paste, then what is left

A failed hard rule stops `build` unless the researcher overrides it, and the
override is recorded in submission.json. Nothing here opens a submission system,
and the draft is only ever looked at, never written.

The upload paths in fields.json are untrusted (the skill wrote them after reading
web pages). A file is looked at only when it sits inside the draft's folder, the
submission folder or the draft's review folder; network (UNC), device and URL paths
are refused from their text alone, before any filesystem call.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from . import records
from .errors import BSError, NotFound, UsageError
from .fsutil import read_text, write_json_atomic, write_text_atomic
from .safety import _INVISIBLE, clean

META, REQUIREMENTS, CHECK, FIELDS, PACKAGE = (
    "submission.json", "requirements.json", "check.json", "fields.json", "package.md")
INPUTS = (REQUIREMENTS, CHECK, FIELDS)
KINDS = ("field", "file", "checklist", "declaration")
RULE_STATUSES = ("fail", "unclear", "pass")      # the order the checklist is shown in
FILL_STATUSES = ("filled", "unfilled")
NOT_FILLED = "Not filled: what is left for you"
WHO_WRITES = {
    REQUIREMENTS: "read the venue's submission pages into it (one item per thing the submission asks for)",
    CHECK: "run the brutal-scholar:venue-check skill as the submission checklist and write its result",
    FIELDS: "draft each requirement's value from the draft",
}
_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_SHOWN = 8          # failed rules named in an error message before "and N more"

# Paths in fields.json come from a skill that read web pages: untrusted. On Windows, a stat of a
# UNC path (\\host\share) makes the machine authenticate to that host and can leak the user's
# NTLM hash, so such a path is refused from its text alone, before any filesystem call.
_UNC = re.compile(r"^[\\/]{2}")                       # \\host, //host, \/host, \\?\, \\.\
_NT_DEVICE = re.compile(r"^[\\/]\?\?[\\/]")          # \??\C:\x
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")    # file:, http: (a drive letter has one character)
_DRIVE = re.compile(r"^[A-Za-z]:")
OUTSIDE = "outside the draft's folder; copy the file into the draft's folder"


class NotReady(BSError):
    code = "NOT_READY"


class HardRuleFailed(BSError):
    code = "HARD_RULE_FAILED"


def _now() -> datetime:
    return datetime.now().astimezone()


# -- start ---------------------------------------------------------------------------------------

def brief_path(paths, key: str, year: int, track: str = "") -> Path:
    """Where venue-intel keeps the venue brief (venues.brief_path: every part checked, kept inside venues/)."""
    from .venues import brief_path as venue_brief_path
    return venue_brief_path(paths, key, year, track)


def draft_slug(draft: Path, reviews: Path) -> str:
    """The draft's folder under reviews/: records.slug of its file name, or a review folder named by its stem."""
    by_name, by_stem = records.slug(draft.name), records.slug(draft.stem)
    for candidate in (by_name, by_stem):
        if (reviews / candidate).is_dir():
            return candidate
    return by_name


def _key(value: str, flag: str) -> str:
    key = (value or "").strip().lower()
    if not _KEY.match(key):
        raise UsageError(f"{clean(value, 60)!r} is not a usable {flag[2:]} key.",
                         f"Use {flag} with a short key of letters, digits and dashes, as "
                         "`brutal-scholar venue find <name>` gives it (for example iclr).")
    return key


def _new_folder(parent: Path, base: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        folder = parent / (base if n == 1 else f"{base}-{n}")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            n += 1


def start(paths, draft: str, venue: str, year: int, track: str = "", now: datetime | None = None) -> dict:
    """A new submission folder for one draft and one venue edition. The draft is not opened."""
    now = now or _now()
    key = _key(venue, "--venue")
    track = _key(track, "--track") if (track or "").strip() else ""
    if not 1900 <= int(year) <= 2200:
        raise UsageError(f"{year} is not a plausible year.", "Use --year with the edition's year, such as 2027.")
    why = _remote(str(draft))
    if why:
        raise UsageError(f"The draft path is {why}.", "Copy the draft to a folder on this machine and pass that path.")
    path = Path(draft).expanduser()
    if not path.exists():
        raise NotFound(f"The draft {clean(str(draft), 300)} does not exist.",
                       "Pass the draft's path, in quotes when it has spaces.")
    path = path.resolve()
    folder = _new_folder(paths.reviews / draft_slug(path, paths.reviews), f"submission-{now:%Y-%m-%d}")
    brief = brief_path(paths, key, int(year), track)
    meta = {"draft": str(path), "venue": key, "year": int(year), "track": track,
            "created": now.isoformat(timespec="seconds"),
            "brief": {"path": str(brief), "exists": brief.is_file()}, "overrides": []}
    write_json_atomic(folder / META, meta)
    return {"dir": str(folder), **meta,
            "inputs": {name: str(folder / name) for name in INPUTS},
            "next": "Write requirements.json, check.json and fields.json in this folder, then run "
                    "`brutal-scholar submission check <dir>` and `brutal-scholar submission build <dir>`."}


def find_folder(value: str, paths_fn) -> Path:
    """The submission folder named by `value`: as given, else under the data folder's reviews/ or root."""
    why = _remote(value)
    if why:
        raise UsageError(f"The submission folder cannot be {why}.",
                         "Use the folder `brutal-scholar submission start` returned, on this machine.")
    given = Path(value).expanduser()
    if (given / META).is_file():
        return given.resolve()
    if not given.is_absolute():
        try:
            paths = paths_fn()
        except BSError:
            paths = None
        if paths is not None:
            for base in (paths.reviews, paths.root):
                if (base / given / META).is_file():
                    return (base / given).resolve()
    raise NotFound(f"{clean(value, 300)} is not a submission folder (it holds no {META}).",
                   "Run `brutal-scholar submission start <draft> --venue <key> --year <year>` "
                   "and use the folder it returns.")


# -- limits --------------------------------------------------------------------------------------

_UNITS = {
    "words": r"words?", "characters": r"characters?|chars?",
    "bytes": r"[kmg]i?b|bytes?", "pages": r"pages?",
    "items": r"(?:[a-z]+\s+)?(?:items?|keywords?|key\s*words?|terms?|areas?|topics?|entries|entry|choices?"
             r"|selections?|tags?|categories|category|subjects?)",
}
_LIMIT = re.compile(r"(?P<n>\d[\d,]*(?:\.\d+)?)\s*-?\s*(?P<unit>" + "|".join(f"(?:{u})" for u in _UNITS.values())
                    + r")\b", re.I)
_MIN = re.compile(r"(at\s+least|minimum|min\.?|no\s+fewer\s+than|no\s+less\s+than)\s*$", re.I)
_BYTES = {"b": 1, "byte": 1, "bytes": 1, "kb": 10**3, "mb": 10**6, "gb": 10**9,
          "kib": 2**10, "mib": 2**20, "gib": 2**30}


def parse_limit(text: str) -> list[dict]:
    """Every limit stated in `text`: [{"unit": words|characters|bytes|pages|items, "max"|"min": n, "text"}]."""
    found = []
    for m in _LIMIT.finditer(text or ""):
        raw_unit = m.group("unit").lower()
        unit = next(name for name, pattern in _UNITS.items() if re.fullmatch(pattern, raw_unit, re.I))
        number = float(m.group("n").replace(",", ""))
        if unit == "bytes":
            number *= _BYTES.get(re.sub(r"\s", "", raw_unit), 1)
        bound = "min" if _MIN.search(text[:m.start()]) else "max"
        found.append({"unit": unit, bound: int(number) if number == int(number) else number,
                      "text": m.group(0).strip()})
    return found


def _size(n: float) -> str:
    for unit, scale in (("GB", 10**9), ("MB", 10**6), ("KB", 10**3)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{int(n)} bytes"


# -- reading the inputs ----------------------------------------------------------------------------

def _read_meta(folder: Path) -> dict:
    try:
        meta = json.loads(read_text(folder / META))
    except FileNotFoundError:
        raise NotFound(f"{folder} holds no {META}.", "Run `brutal-scholar submission start` first.")
    except ValueError as exc:
        raise NotReady(f"{META} does not parse: {exc}",
                       "Start a new folder with `brutal-scholar submission start`.")
    if not isinstance(meta, dict) or not meta.get("draft") or not meta.get("venue"):
        raise NotReady(f"{META} lacks the draft or the venue.",
                       "Start a new folder with `brutal-scholar submission start`.")
    return meta


def _read_list(folder: Path, name: str):
    """(list, None), or (None, "missing") or (None, what is wrong)."""
    path = folder / name
    if not path.is_file():
        return None, "missing"
    try:
        data = json.loads(read_text(path))
    except (ValueError, UnicodeDecodeError) as exc:
        return None, f"does not parse as JSON ({exc})"
    if not isinstance(data, list):
        return None, "is not a JSON list"
    return data, None


def _text_field(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _requirements(raw: list, problems: list, warnings: list) -> list[dict]:
    out, seen = [], set()
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            problems.append(f"{REQUIREMENTS} item {i} is not an object")
            continue
        rid = _text_field(item.get("id"))
        if not rid:
            problems.append(f"{REQUIREMENTS} item {i} has no id")
            continue
        if rid in seen:
            problems.append(f"{REQUIREMENTS}: the id {rid!r} appears twice")
            continue
        seen.add(rid)
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in KINDS:
            problems.append(f"{REQUIREMENTS}: {rid}: kind {kind!r} is not one of {', '.join(KINDS)}")
            continue
        required = item.get("required", True)
        if "required" not in item:
            warnings.append(f"{REQUIREMENTS}: {rid} does not say whether it is required; taken as required")
        if not isinstance(required, bool):
            problems.append(f"{REQUIREMENTS}: {rid}: required must be true or false")
            continue
        limit = item.get("limit") or ""
        if not isinstance(limit, str):
            warnings.append(f"{REQUIREMENTS}: {rid}: the limit {limit!r} has no unit, so it is not checked")
            limit = str(limit)
        source = _text_field(item.get("source"))
        if not source:
            warnings.append(f"{REQUIREMENTS}: {rid} has no source link")
        out.append({"id": rid, "kind": kind, "label": _text_field(item.get("label")) or rid,
                    "required": required, "limit": limit.strip(), "limits": parse_limit(limit), "source": source})
    return out


def _rules(raw: list, problems: list, warnings: list) -> list[dict]:
    out = []
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            problems.append(f"{CHECK} item {i} is not an object")
            continue
        rule = _text_field(item.get("rule"))
        status = str(item.get("status") or "").strip().lower()
        hard = item.get("hard")
        name = rule or f"item {i}"
        if not rule:
            problems.append(f"{CHECK} item {i} has no rule")
            continue
        if status not in RULE_STATUSES:
            problems.append(f"{CHECK}: {clean(name, 80)}: status {status!r} is not pass, fail or unclear")
            continue
        if not isinstance(hard, bool):
            problems.append(f"{CHECK}: {clean(name, 80)}: hard must be true or false")
            continue
        source = _text_field(item.get("source"))
        if not source:
            warnings.append(f"{CHECK}: {clean(name, 80)} has no source link")
        out.append({"rule": rule, "status": status, "hard": hard, "source": source,
                    "note": _text_field(item.get("note")) or _text_field(item.get("evidence"))})
    return out


def _has_value(value) -> bool:
    """Whether a value says something. False is an answer ("No"); None, "" and [] are not."""
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(_has_value(v) for v in value)
    if isinstance(value, dict):
        return _has_value(value.get("answer", value.get("value")))
    return True


def _fields(raw: list, known: set, problems: list, warnings: list) -> dict:
    out = {}
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            problems.append(f"{FIELDS} item {i} is not an object")
            continue
        fid = _text_field(item.get("id"))
        if not fid:
            problems.append(f"{FIELDS} item {i} has no id")
            continue
        if fid in out:
            problems.append(f"{FIELDS}: the id {fid!r} appears twice")
            continue
        status = item.get("status")
        status = ("filled" if _has_value(item.get("value")) else "unfilled") if status is None \
            else str(status).strip().lower()
        if status not in FILL_STATUSES:
            problems.append(f"{FIELDS}: {fid}: status {status!r} is not filled or unfilled")
            continue
        out[fid] = {"value": item.get("value"), "status": status, "note": _text_field(item.get("note")),
                    "justification": item.get("justification")}
    for fid in sorted(set(out) - known):
        warnings.append(f"{FIELDS}: {fid} is not in {REQUIREMENTS}, so it is left out of the package")
    return out


# -- evaluating each requirement -------------------------------------------------------------------

def _tidy(text: str) -> tuple[str, int]:
    """Text safe to paste: no invisible or control characters (newlines and tabs kept). (text, removed)."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    kept = _INVISIBLE.sub("", text)
    kept = "".join(ch for ch in kept if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    return kept.strip(), len(text) - len(kept)


def _as_text(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return str(value.get("answer", value.get("value", "")) or "")
    if isinstance(value, (list, tuple)):
        return "\n".join(_as_text(v) for v in value if _has_value(v))
    return "" if value is None else str(value)


def _check_limits(entry: dict, text: str, items: list | None) -> None:
    words, chars = len(text.split()), len(text)
    entry["counts"] = {"words": words, "characters": chars, **({"items": len(items)} if items is not None else {})}
    for lim in entry["limits"]:
        unit = lim["unit"]
        if unit == "pages":
            entry["unchecked"].append(f"{lim['text']}: page counts are not checked here; see the checklist")
            continue
        if unit == "bytes":
            continue                     # a file size; checked on the files themselves
        if unit == "items":
            if items is None:
                entry["unchecked"].append(f"{lim['text']}: the value is not a list, so this is not counted")
                continue
            have = len(items)
        else:
            have = words if unit == "words" else chars
        if "max" in lim and have > lim["max"]:
            entry["over"] = True
            entry["left"].append(f"over the limit: {have} {unit}, the limit is {lim['text']}")
        if "min" in lim and have < lim["min"]:
            entry["left"].append(f"under the minimum: {have} {unit}, the minimum is {lim['text']}")


def _remote(text: str) -> str | None:
    """Why a path must never reach the filesystem (network, device, URL, control character), else None."""
    if any(ord(ch) < 32 for ch in text):
        return "a path with a control character in it"
    if _UNC.match(text) or _NT_DEVICE.match(text):
        return "a network (UNC) or device path"
    if _SCHEME.match(text):
        return "a URL, not a file on this machine"
    return None


def _inside(path: str, roots: list[str]) -> bool:
    path = os.path.normcase(path)
    for root in roots:
        root = os.path.normcase(root)
        try:
            if os.path.commonpath([path, root]) == root:
                return True
        except ValueError:           # another drive, or one relative and one absolute
            continue
    return False


def _upload(raw: str, base: Path, roots: list[str]) -> tuple[str | None, str | None]:
    """(the file's real path, None), or (None, why it is refused).

    Every check before `realpath` is on the text alone, so a refused path never reaches the
    filesystem; `realpath` then catches a link inside the folder that points out of it.
    """
    why = _remote(raw)
    if why:
        return None, why + "; copy the file into the draft's folder"
    if _DRIVE.match(raw):
        if not re.match(r"^[A-Za-z]:[\\/]", raw):
            return None, "a drive-relative path; give the full path"
        if os.path.splitdrive(str(base))[0][:2].casefold() != raw[:2].casefold():
            return None, "on another drive than the draft; copy the file into the draft's folder"
    lexical = os.path.normpath(os.path.join(str(base), raw))
    if _remote(lexical) or not _inside(lexical, roots):
        return None, OUTSIDE
    real = os.path.realpath(lexical)
    if _remote(real) or not _inside(real, roots):
        return None, OUTSIDE
    return real, None


def _roots(folder: Path, base: Path) -> list[str]:
    """Where an upload may live: the draft's folder, the submission folder and the draft's review folder."""
    roots = []
    for place in (base, folder, folder.parent):
        text = os.path.normpath(str(place))
        if not _remote(text):
            roots += [text, os.path.realpath(text)]
    return list(dict.fromkeys(roots))


def _evaluate(req: dict, field: dict | None, base: Path, roots: list[str]) -> dict:
    entry = {**req, "status": "unfilled", "paste": "", "answer": "", "files": [], "note": "",
             "partial": "", "counts": {}, "left": [], "unchecked": [], "over": False, "removed": 0}
    if field is None:
        entry["left"].append("no value was written for it")
        return entry
    entry["note"] = field["note"]
    value = field["value"]
    if field["status"] == "unfilled":
        entry["left"].append("not filled")
        if _has_value(value) and req["kind"] != "file":
            entry["partial"], entry["removed"] = _tidy(_as_text(value))
        return entry
    if not _has_value(value):
        entry["left"].append("marked filled, but the value is empty")
        return entry
    entry["status"] = "filled"

    if req["kind"] == "file":
        names = value if isinstance(value, (list, tuple)) else [value]
        caps = [lim for lim in req["limits"] if lim["unit"] == "bytes" and "max" in lim]
        for name in (str(n).strip() for n in names if _has_value(n)):
            real, why = _upload(name, base, roots)
            if why:
                entry["files"].append({"path": name, "exists": None, "size": None, "refused": why})
                entry["left"].append(f"refused {name}: {why}")
                continue
            path = Path(real)
            info = {"path": str(path), "exists": path.is_file(), "size": None}
            if path.is_dir():
                entry["left"].append(f"{path} is a folder; the submission takes a file (zip it)")
            elif not path.is_file():
                entry["left"].append(f"file not found: {path}")
            else:
                info["size"] = path.stat().st_size
                for lim in caps:
                    if info["size"] > lim["max"]:
                        entry["over"] = True
                        entry["left"].append(f"{path.name} is {_size(info['size'])}, over the {lim['text']} limit")
            entry["files"].append(info)
        for lim in req["limits"]:
            if lim["unit"] == "pages":
                entry["unchecked"].append(f"{lim['text']}: page counts are not checked here; see the checklist")
        return entry

    if req["kind"] == "checklist":
        answer = value.get("answer", value.get("value")) if isinstance(value, dict) else value
        justification = value.get("justification") if isinstance(value, dict) else field.get("justification")
        entry["answer"], removed = _tidy(_as_text(answer))
        entry["paste"], more = _tidy(_as_text(justification))
        entry["removed"] = removed + more
        if not entry["answer"]:
            entry["left"].append("no answer chosen")
        _check_limits(entry, entry["paste"], None)
        return entry

    items = None
    if isinstance(value, (list, tuple)):
        items = [t for t in (_tidy(_as_text(v))[0] for v in value) if t]
    entry["paste"], entry["removed"] = _tidy(_as_text(value))
    _check_limits(entry, entry["paste"], items)
    return entry


def _load(folder: Path) -> dict:
    meta = _read_meta(folder)
    problems, warnings, missing, raw = [], [], [], {}
    for name in INPUTS:
        data, err = _read_list(folder, name)
        if err == "missing":
            missing.append(name)
        elif err:
            problems.append(f"{name} {err}")
        raw[name] = data
    reqs = _requirements(raw[REQUIREMENTS], problems, warnings) if raw[REQUIREMENTS] is not None else []
    if raw[REQUIREMENTS] == []:
        problems.append(f"{REQUIREMENTS} lists no requirements")
    rules = _rules(raw[CHECK], problems, warnings) if raw[CHECK] is not None else []
    if raw[CHECK] == []:
        problems.append(f"{CHECK} lists no rules: the submission checklist has not run")
    fields = _fields(raw[FIELDS], {r["id"] for r in reqs}, problems, warnings) if raw[FIELDS] is not None else {}
    draft = Path(str(meta["draft"]))
    base = draft if not _remote(str(draft)) and draft.is_dir() else draft.parent
    roots = _roots(folder, base)
    entries = [_evaluate(r, fields.get(r["id"]), base, roots) for r in reqs]
    for e in entries:
        if e["removed"]:
            warnings.append(f"{e['id']}: {e['removed']} invisible or control characters were removed from the value")
    return {"folder": folder, "meta": meta, "problems": problems, "warnings": warnings, "missing": missing,
            "requirements": reqs, "rules": rules, "entries": entries}


def _left(entries: list[dict]) -> list[dict]:
    """Every requirement with something left for the researcher: required ones first, then in order."""
    rows = [e for e in entries if e["left"]]
    return sorted(rows, key=lambda e: not e["required"])


def _counts(state: dict) -> dict:
    entries, rules = state["entries"], state["rules"]
    left = [e for e in entries if e["left"]]
    return {"requirements": len(entries), "ready": len(entries) - len(left),
            "left_required": sum(e["required"] for e in left), "left_optional": sum(not e["required"] for e in left),
            "over_limit": sum(e["over"] for e in entries),
            "files_missing": sum(1 for e in entries for f in e["files"] if f["exists"] is False),
            "files_refused": sum(1 for e in entries for f in e["files"] if f.get("refused")),
            "rules": {s: sum(r["status"] == s for r in rules) for s in ("pass", "fail", "unclear")}}


def _rule_view(rule: dict) -> dict:
    return {"rule": clean(rule["rule"], 300), "hard": rule["hard"], "source": clean(rule["source"], 300),
            "note": clean(rule["note"], 300)}


def _left_view(entry: dict, number: int) -> dict:
    return {"id": clean(entry["id"], 120), "label": clean(entry["label"], 200), "kind": entry["kind"],
            "required": entry["required"], "section": number,
            "reasons": [clean(r, 300) for r in entry["left"]], "note": clean(entry["note"], 300)}


def _blocking(state: dict) -> list[str]:
    reasons = [f"{name} is missing: {WHO_WRITES[name]}" for name in state["missing"]]
    return reasons + list(state["problems"])


# -- check ---------------------------------------------------------------------------------------

def check(folder: Path) -> dict:
    """Validate the three inputs. `ready` is true when `build` will run without --override."""
    state = _load(folder)
    rules = state["rules"]
    failed_hard = [r for r in rules if r["status"] == "fail" and r["hard"]]
    reasons = _blocking(state) + [f"a hard rule failed: {clean(r['rule'], 200)}" for r in failed_hard]
    numbers = {e["id"]: i for i, e in enumerate(state["entries"], 1)}
    left = [_left_view(e, numbers[e["id"]]) for e in _left(state["entries"])]
    overrides = state["meta"].get("overrides") or []
    package = folder / PACKAGE
    return {"dir": str(folder), "ready": not reasons, "complete": not reasons and not left,
            "reasons": [clean(r, 400) for r in reasons],
            "missing_inputs": state["missing"], "problems": [clean(p, 400) for p in state["problems"]],
            "failed_hard": [_rule_view(r) for r in failed_hard],
            "failed_soft": [_rule_view(r) for r in rules if r["status"] == "fail" and not r["hard"]],
            "unclear": [_rule_view(r) for r in rules if r["status"] == "unclear"],
            "left": left, "counts": _counts(state),
            "override": overrides[-1] if overrides else None,
            "package": str(package) if package.is_file() else None,
            "warnings": [clean(w, 400) for w in state["warnings"]]}


# -- build ---------------------------------------------------------------------------------------

def _listed(items: list[str]) -> str:
    shown = "; ".join(items[:_SHOWN])
    return shown + (f"; and {len(items) - _SHOWN} more" if len(items) > _SHOWN else "")


def build(folder: Path, override: bool = False, now: datetime | None = None) -> dict:
    """Write package.md. Refuses on missing or broken inputs, and on a failed hard rule without `override`."""
    now = now or _now()
    state = _load(folder)
    blocking = _blocking(state)
    if blocking:
        raise NotReady("The package cannot be built yet: " + _listed([clean(b, 300) for b in blocking]) + ".",
                       "Write the missing or broken files as the brutal-scholar:submission-package skill says, "
                       f"then run `brutal-scholar submission check \"{folder}\"`.")
    meta = state["meta"]
    failed_hard = [r for r in state["rules"] if r["status"] == "fail" and r["hard"]]
    warnings = list(state["warnings"])
    record = None
    if failed_hard and not override:
        names = [clean(r["rule"], 200) for r in failed_hard]
        raise HardRuleFailed(
            f"{len(names)} hard rule{'s' if len(names) > 1 else ''} of the venue failed: {_listed(names)}. "
            "A submission that breaks a hard rule is usually desk-rejected, so no package was built.",
            "Fix the draft and run the brutal-scholar:venue-check skill again. Only if the researcher explicitly "
            f"says to go ahead anyway, run `brutal-scholar submission build \"{folder}\" --override`; "
            "the override is recorded.")
    if failed_hard:
        record = {"at": now.isoformat(timespec="seconds"), "rules": [r["rule"] for r in failed_hard]}
        meta["overrides"] = list(meta.get("overrides") or []) + [record]
    elif override:
        warnings.append("--override was not needed: no hard rule failed, so nothing was overridden")
    package = folder / PACKAGE
    write_text_atomic(package, render(state, now, record))
    meta["built"] = now.isoformat(timespec="seconds")
    write_json_atomic(folder / META, meta)
    numbers = {e["id"]: i for i, e in enumerate(state["entries"], 1)}
    return {"dir": str(folder), "package": str(package),
            "left": [_left_view(e, numbers[e["id"]]) for e in _left(state["entries"])],
            "unclear": [_rule_view(r) for r in state["rules"] if r["status"] == "unclear"],
            "counts": _counts(state), "override": record,
            "warnings": [clean(w, 400) for w in warnings]}


# -- rendering -----------------------------------------------------------------------------------

def _one_line(text: str, limit: int = 2000) -> str:
    return clean(text, limit)


def _cell(text: str) -> str:
    return _one_line(text, 600).replace("|", "\\|")


def _link(url: str) -> str:
    url = _one_line(url, 600)
    if not url:
        return "not given"
    return f"<{url}>" if re.match(r"https?://\S+$", url) else f"`{url}`"


def _code(text: str) -> str:
    """A fenced block that `text` cannot close early."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def _summary(entry: dict) -> str:
    parts = [f"`{_one_line(entry['id'], 120)}`", entry["kind"], "required" if entry["required"] else "optional",
             f"limit: {_one_line(entry['limit'], 200)}" if entry["limit"] else "no limit given"]
    counts = entry["counts"]
    if counts and entry["kind"] != "file":
        shown = [f"{counts['words']} words", f"{counts['characters']} characters"]
        if "items" in counts:
            shown.insert(0, f"{counts['items']} items")
        parts.append(", ".join(shown))
    return " · ".join(parts)


def _section(number: int, entry: dict) -> list[str]:
    lines = [f"### {number}. {_one_line(entry['label'], 300)}", "", _summary(entry), "",
             f"Source: {_link(entry['source'])}", ""]
    if entry["left"]:
        lines += ["**Left for you:** " + "; ".join(_one_line(r, 400) for r in entry["left"]) + ".", ""]
    else:
        lines += ["Ready.", ""]
    if entry["kind"] == "file":
        if entry["files"]:
            lines.append("Upload:")
            for f in entry["files"]:
                if f.get("refused"):
                    state = f"**refused**, {_one_line(f['refused'], 300)}"
                else:
                    state = f"found, {_size(f['size'])}" if f["exists"] else "**not found**"
                lines.append(f"- `{_one_line(f['path'], 400).replace('`', chr(39))}`: {state}")
            lines.append("")
    elif entry["kind"] == "checklist" and entry["status"] == "filled":
        lines += [f"Answer: **{_one_line(entry['answer'], 200) or 'none'}**", ""]
        if entry["paste"]:
            lines += ["Justification:", "", _code(entry["paste"]), ""]
    elif entry["status"] == "filled":
        lines += [_code(entry["paste"]), ""]
    elif entry["partial"]:
        lines += ["A partial draft, not ready to paste:", "", _code(entry["partial"]), ""]
    for item in entry["unchecked"]:
        lines += [f"Not checked: {_one_line(item, 300)}.", ""]
    if entry["note"]:
        lines += [f"Note: {_one_line(entry['note'])}", ""]
    return lines


def render(state: dict, built: datetime, override: dict | None = None) -> str:
    meta, entries, rules = state["meta"], state["entries"], state["rules"]
    counts = _counts(state)
    draft = Path(meta["draft"])
    track = meta.get("track") or ""
    brief = meta.get("brief") or {}
    brief_text = str(brief.get("path") or "")
    brief_found = bool(brief_text) and not _remote(brief_text) and Path(brief_text).is_file()
    edition = f"{meta['venue']} {meta['year']}" + (f", track {track}" if track else "")
    sources = list(dict.fromkeys(s for s in [e["source"] for e in entries] + [r["source"] for r in rules] if s))
    lines = [f"# Submission package: {_one_line(draft.name, 200)} for {edition}", "",
             f"- Draft: `{draft}`",
             f"- Venue: `{meta['venue']}`, year {meta['year']}" + (f", track `{track}`" if track else ", no track"),
             f"- Built: {built.isoformat(timespec='seconds')}",
             f"- Venue brief: `{brief_text or 'not recorded'}`" + (" (found)" if brief_found else " (not found)"),
             f"- Folder: `{state['folder']}`",
             "- Sources:" if sources else "- Sources: none given"]
    lines += [f"  - {_link(s)}" for s in sources]
    lines += ["",
              "Made by brutal-scholar from your draft and the venue's own pages. Nothing was sent anywhere and "
              "nothing was entered into a submission system: you paste each value in yourself. Check every value "
              "against your draft before you submit.", "",
              f"**At a glance:** {counts['requirements']} requirements, {counts['ready']} ready, "
              f"{counts['left_required'] + counts['left_optional']} left for you "
              f"({counts['left_required']} required); checklist: {counts['rules']['pass']} pass, "
              f"{counts['rules']['fail']} fail, {counts['rules']['unclear']} unclear.", ""]
    if override:
        lines += [f"**Built with `--override`.** On {override['at']} the researcher chose to build this package "
                  "although these hard rules failed:", ""]
        lines += [f"- {_one_line(r, 400)}" for r in override["rules"]]
        lines += ["", "A submission that breaks a hard rule is usually desk-rejected.", ""]

    lines += ["## Submission checklist", "",
              "The venue's rules, checked against the draft before this package was built.", "",
              "| Result | Hard rule | Rule | Source | Note |", "|---|---|---|---|---|"]
    for r in sorted(rules, key=lambda r: RULE_STATUSES.index(r["status"])):
        lines.append(f"| {r['status']} | {'yes' if r['hard'] else 'no'} | {_cell(r['rule'])} | "
                     f"{_link(r['source']) if r['source'] else 'not given'} | {_cell(r['note'])} |")
    lines += ["", "## Requirements", "",
              "One section per item the venue's submission asks for, in the venue's order.", ""]
    for number, entry in enumerate(entries, 1):
        lines += _section(number, entry)

    numbers = {e["id"]: i for i, e in enumerate(entries, 1)}
    left = _left(entries)
    lines += [f"## {NOT_FILLED}", ""]
    if not left:
        lines += ["Nothing: every requirement is filled and within its limit.", ""]
    for heading, group in (("Required", [e for e in left if e["required"]]),
                           ("Optional", [e for e in left if not e["required"]])):
        if group:
            lines += [f"{heading}:", ""]
            for e in group:
                note = f" Note: {_one_line(e['note'], 600)}" if e["note"] else ""
                lines.append(f"- [ ] **{_one_line(e['label'], 200)}** (`{_one_line(e['id'], 120)}`, section "
                             f"{numbers[e['id']]}): " + "; ".join(_one_line(r, 400) for r in e["left"]) + "." + note)
            lines.append("")
    failed = [r for r in rules if r["status"] == "fail"]
    if failed:
        lines += ["Rules that failed:", ""]
        lines += [f"- [ ] {_one_line(r['rule'], 400)} ({'hard' if r['hard'] else 'soft'}; {_link(r['source'])})"
                  for r in failed]
        lines.append("")
    unclear = [r for r in rules if r["status"] == "unclear"]
    if unclear:
        lines += ["Rules marked unclear, to check yourself:", ""]
        lines += [f"- [ ] {_one_line(r['rule'], 400)} ({_link(r['source'])})" for r in unclear]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
