"""Collaboration records and the send log. WORKSTREAM I owns this file.

Mail and calendars are read through the researcher's Claude connectors (Gmail,
Google Calendar), never here: this module holds no key, opens no connection and
never stores a message body. It keeps

* teams    `collab/teams/<id>.md`      front matter `id, name, projects, people`
* people   `collab/people/<slug>.md`   front matter `email, name, teams`
* what the skills produce: meeting docs, digests, reply drafts and the triage list
  (thread ids and project links only)
* the send log `logs/sent.jsonl`: one line per mail, reply or invite sent after an
  explicit yes (ADR 0006). `log_send` refuses a record with no confirmation, with
  no account or recipient, or whose content differs from the content shown.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

from .errors import BSError, NotFound, UsageError
from .fsutil import append_jsonl, read_text
from .records import BadRecord, read_record, slug, split_front_matter, write_record
from .safety import _INVISIBLE, clean

SEND_KINDS = ("mail", "reply", "invite")
DOC_KINDS = ("meeting", "digest", "draft")
PERIODS = ("daily", "weekly")
DOC_FOLDERS = {"meeting": "meetings", "digest": "digests", "draft": "drafts"}

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_IDEA_ID = re.compile(r"\bidea-\d{4,}\b")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_THREAD = re.compile(r"^[A-Za-z0-9_.:@=+-]{1,200}$")
# One address: local@domain.tld, or Name <local@domain.tld>. A display name holds no @, <, >, comma or
# semicolon, so one entry can neither hide a second recipient nor show one address while using another.
_ADDR = r"[^\s@<>,;\"()\[\]\\]+@[^\s@<>,;\"()\[\]\\]+\.[^\s@<>,;\"()\[\]\\]+"
_EMAIL = re.compile(rf"^{_ADDR}$")
_NAMED = re.compile(rf"^[^<>@,;]+?\s*<{_ADDR}>$")
# Characters that would let the card show one thing while another is sent: control characters (line
# breaks included), format characters (zero-width, bidi overrides and isolates, the tag block U+E0000 to
# U+E007F), private-use and unassigned code points, surrogates, and line and paragraph separators.
_HIDDEN_CATEGORIES = ("Cc", "Cf", "Co", "Cn", "Cs", "Zl", "Zp")
# A body may also hold line breaks, tabs, and the two joiners some scripts and emoji sequences need.
_BODY_ALLOWED = {"\n", "\t", "\u200c", "\u200d"}
_CONTROL_NAMES = {"\n": "LINE FEED", "\r": "CARRIAGE RETURN", "\t": "CHARACTER TABULATION"}
_CATEGORY_NAMES = {"Cc": "control character", "Co": "private-use character", "Cn": "unassigned code point",
                   "Cs": "surrogate"}

# Fields a send record may carry. Anything else (a body, a snippet) is not logged.
_SEND_FIELDS = ("kind", "account", "to", "cc", "bcc", "subject", "content_sha256", "confirmed",
                "connector_result", "includes_ideas", "includes_drafts", "attachments", "thread_id",
                "event", "project", "team")
_TRIAGE_FIELDS = ("thread_id", "project", "team", "person", "waiting_since", "account")
_SCALAR_MAX = 300


class SendRefused(BSError):
    """A send record the log will not take. The code says why."""
    code = "SEND_REFUSED"


# -- time ------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _day(value: str | None) -> str:
    """YYYY-MM-DD: the value given, checked, or today (local)."""
    if not value:
        return date.today().isoformat()
    value = str(value).strip()
    try:
        if _DATE.match(value):
            date.fromisoformat(value)
            return value
    except ValueError:
        pass
    raise UsageError(f"{clean(value, 40)!r} is not a date.", "Give dates as YYYY-MM-DD, e.g. 2026-12-14.")


def _iso(value) -> str | None:
    """The value as an ISO date-time, or None when it is not one."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).isoformat()
    except ValueError:
        return None


# -- content hashing ---------------------------------------------------------------

def normalize_text(text: str) -> str:
    """The text as it is hashed: LF line endings, no leading BOM, no trailing line ends.

    A heredoc adds a final line end and a connector body may not have one; a final
    line end is not content, so it does not change the hash.
    """
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("﻿"):
        text = text[1:]
    return text.rstrip("\n")


def content_hash(text: str) -> str:
    """SHA-256 (hex) of the UTF-8 text with LF line endings."""
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def idea_ids(text: str) -> list[str]:
    """Idea IDs named in a text, in order, each once (an outgoing text names one only when picked)."""
    seen: list[str] = []
    for m in _IDEA_ID.findall(str(text or "")):
        if m not in seen:
            seen.append(m)
    return seen


def hash_report(text: str) -> dict:
    norm = normalize_text(text)
    return {"sha256": content_hash(text), "chars": len(norm), "lines": len(norm.split("\n")) if norm else 0,
            "idea_ids": idea_ids(norm)}


# -- the send card: everything the researcher sees before a yes ---------------------

def _refuse(code: str, message: str, fix: str):
    raise SendRefused(message, fix, code=code)


def _hidden(text: str, body: bool = False) -> tuple[int, str] | None:
    """(position from 1, character) of the first character the researcher would not see as sent, or None.

    A header allows none of them. A body allows line breaks, tabs, ZWNJ and ZWJ, and nothing else from
    the hidden categories or `safety._INVISIBLE`.
    """
    for pos, ch in enumerate(text, 1):
        if body and ch in _BODY_ALLOWED:
            continue
        if unicodedata.category(ch) in _HIDDEN_CATEGORIES or _INVISIBLE.match(ch):
            return pos, ch
    return None


def _describe(pos: int, ch: str) -> str:
    """e.g. "U+E0041 TAG LATIN CAPITAL LETTER A at character 512"."""
    name = _CONTROL_NAMES.get(ch) or unicodedata.name(ch, "") or _CATEGORY_NAMES.get(unicodedata.category(ch), "")
    return f"U+{ord(ch):04X}{(' ' + name) if name else ''} at character {pos}"


def _refuse_hidden(field: str, found: tuple[int, str], header: bool = True):
    pos, ch = found
    what = "a line break" if header and ch in "\r\n" else "a hidden character"
    _refuse("UNSAFE_TEXT", f"`{field}` contains {what}: {_describe(pos, ch)}.",
            ("Each header is one visible line. " if header else "")
            + "Remove hidden characters from the draft and show it again. Never strip them quietly: "
              "the card must show exactly what is sent.")


def _one_line(value, field: str) -> str:
    """A header value: one visible line, checked before anything is trimmed."""
    text = "" if value is None else str(value)
    found = _hidden(text)
    if found is not None:
        _refuse_hidden(field, found)
    return text.strip()


def _addresses(value, field: str) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        _refuse("BAD_SEND_RECORD", f"`{field}` is not a list of addresses.",
                f'Give `{field}` as a list, e.g. ["ada@lab.org"].')
    out = []
    for item in value:
        text = _one_line(item, field)
        if not text:
            continue
        out.append(_one_address(text, field))
    return out


def _one_address(text: str, field: str) -> str:
    if "," in text or ";" in text:
        _refuse("BAD_SEND_RECORD", f"{clean(text, 80)!r} in `{field}` holds more than one address.",
                f"Give one address per entry: [\"ada@lab.org\", \"bo@lab.org\"].")
    if len(text) > 320 or not (_EMAIL.match(text) or _NAMED.match(text)):
        _refuse("BAD_SEND_RECORD", f"{clean(text, 80)!r} in `{field}` is not one address.",
                "Give each as name@domain.org or Name <name@domain.org>, with no @ in the name.")
    return text


def _str_list(value, field: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, (str, int)) for v in value):
        _refuse("BAD_SEND_RECORD", f"`{field}` is not a list of names.", f"Give `{field}` as a list of strings.")
    return [s for s in (_one_line(v, field) for v in value) if s]


def _require_account(value) -> str:
    account = _one_line(value, "account")
    if not account:
        _refuse("NO_ACCOUNT", "The record names no sending account.",
                "Show the sending account (the connected Gmail or Calendar address) with the content, "
                "get the yes, and put it in `account`.")
    return _one_address(account, "account")


def _require_recipients(to, cc, bcc) -> None:
    if not (to or cc or bcc):
        _refuse("NO_RECIPIENTS", "The record names no recipient.",
                "Put at least one address in `to` (for an invite: the attendees), show it, and ask again.")


def _check_kind(kind) -> str:
    if kind not in SEND_KINDS:
        _refuse("BAD_SEND_RECORD", f"{clean(str(kind), 40)!r} is not a kind of send.",
                f"Set `kind` to one of: {', '.join(SEND_KINDS)}.")
    return kind


def _scalars(value, field: str, dropped: list[str], one_line: bool = False) -> dict:
    """Keep only short scalar values (ids, links, statuses); never a body or a nested copy of the message."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        dropped.append(field)
        return {}
    out = {}
    for key, v in value.items():
        if isinstance(v, bool) or isinstance(v, (int, float)) or v is None:
            out[str(key)[:60]] = v
        elif isinstance(v, str) and len(v) <= _SCALAR_MAX:
            out[str(key)[:60]] = _one_line(v, f"{field}.{key}") if one_line else v
        else:
            dropped.append(f"{field}.{key}")
    return out


def message_fields(message: dict) -> dict:
    """The fields of one outgoing message, checked: what `render_card` shows and the connector sends."""
    if not isinstance(message, dict):
        _refuse("BAD_SEND_RECORD", "The message is not a JSON object.", "Pass one JSON object, as the skill shows.")
    kind = _check_kind(message.get("kind"))
    body = normalize_text(message.get("body") or "")
    found = _hidden(body, body=True)
    if found is not None:
        _refuse_hidden("body", found, header=False)
    m = {"kind": kind, "account": _require_account(message.get("account")),
         "to": _addresses(message.get("to"), "to"), "cc": _addresses(message.get("cc"), "cc"),
         "bcc": _addresses(message.get("bcc"), "bcc"), "subject": _one_line(message.get("subject"), "subject"),
         "body": body, "attachments": _str_list(message.get("attachments"), "attachments")}
    _require_recipients(m["to"], m["cc"], m["bcc"])
    if kind == "reply":
        m["thread_id"] = _one_line(message.get("thread_id"), "thread_id")
        if not m["thread_id"]:
            _refuse("BAD_SEND_RECORD", "A reply names no thread.", "Put the thread's id in `thread_id`.")
    if kind == "invite":
        event = message.get("event") if isinstance(message.get("event"), dict) else {}
        m["event"] = {k: _one_line(event.get(k), f"event.{k}") for k in ("start", "end", "timezone", "location")}
        if not (m["event"]["start"] and m["event"]["end"]):
            _refuse("BAD_SEND_RECORD", "An invite needs a start and an end.",
                    "Put `event: {start, end, timezone}` in the message.")
        if not m["subject"]:
            _refuse("BAD_SEND_RECORD", "An invite needs a title.", "Put the event title in `subject`.")
    elif not m["body"].strip():
        _refuse("BAD_SEND_RECORD", "The message has no body.", "Write the text to send in `body`.")
    return m


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def render_card(message: dict) -> str:
    """The exact text shown to the researcher before a yes. Its hash is what the log checks.

    Every header is one checked line, the counts come first, and the body follows a fixed separator
    line that states how many lines it has, so neither a header value nor the body can pose as a header.
    """
    m = message_fields(message)
    kind = m["kind"]
    none = "(none)"
    everyone = m["to"] + m["cc"] + m["bcc"]
    lines = [f"Send: {kind}", f"From: {m['account']}",
             f"{_count(len(everyone), 'recipient')}: {', '.join(everyone)}",
             f"{_count(len(m['attachments']), 'attachment')}: {', '.join(m['attachments']) or none}",
             f"{'Attendees' if kind == 'invite' else 'To'}: {', '.join(m['to']) or none}",
             f"Cc: {', '.join(m['cc']) or none}"]
    if m["bcc"]:
        lines.append(f"Bcc: {', '.join(m['bcc'])}")
    if kind == "reply":
        lines.append(f"In reply to thread: {m['thread_id']}")
    lines.append(f"{'Title' if kind == 'invite' else 'Subject'}: {m['subject'] or none}")
    if kind == "invite":
        ev = m["event"]
        lines += [f"Starts: {ev['start']}", f"Ends: {ev['end']}", f"Time zone: {ev['timezone'] or none}",
                  f"Location: {ev['location'] or none}"]
    body = m["body"].split("\n") if m["body"] else []
    lines.append(f"==== {_count(len(body), 'line')} of body follow. Every header is above this line. ====")
    lines += body or [none]
    lines.append("==== End of body. ====")
    return "\n".join(lines)


def card(message: dict) -> dict:
    text = render_card(message)
    m = message_fields(message)
    return {"card": text, "sha256": content_hash(text), "kind": m["kind"], "account": m["account"],
            "recipients": m["to"] + m["cc"] + m["bcc"], "idea_ids": idea_ids(text)}


# -- the send log -------------------------------------------------------------------

def validate_send(record: dict) -> tuple[dict, list[str]]:
    """The record to log, and what was left out of it. Raises SendRefused; never writes."""
    if not isinstance(record, dict):
        _refuse("BAD_SEND_RECORD", "The send record is not a JSON object.", "Pass one JSON object on standard input.")
    kind = _check_kind(record.get("kind"))
    confirmed = record.get("confirmed")
    no_yes = "Show the full content, the account and every recipient, and send only after an explicit yes."
    if not isinstance(confirmed, dict) or not confirmed:
        _refuse("NOT_CONFIRMED", "The record has no confirmation: nothing may be sent or logged without a yes.",
                no_yes)
    if confirmed.get("by") != "researcher":
        _refuse("NOT_CONFIRMED", "The confirmation is not the researcher's own yes.",
                "Only the researcher's explicit yes in this conversation counts. " + no_yes)
    at = _iso(confirmed.get("at"))
    if not at:
        _refuse("NOT_CONFIRMED", "The confirmation has no time.", "Put the time of the yes in `confirmed.at` (ISO).")
    shown = str(confirmed.get("shown_sha256") or "").strip().lower()
    if not _HEX64.match(shown):
        _refuse("NOT_CONFIRMED", "The confirmation does not say what was shown (`confirmed.shown_sha256`).",
                "Hash the card shown to the researcher with `brutal-scholar collab hash --from -`.")
    content = str(record.get("content_sha256") or "").strip().lower()
    if not _HEX64.match(content):
        _refuse("BAD_SEND_RECORD", "The record has no hash of the content sent (`content_sha256`).",
                "Hash the content sent with `brutal-scholar collab hash --from -`.")
    if shown != content:
        _refuse("CONTENT_CHANGED", "The content sent is not the content the researcher saw and confirmed.",
                "Show the changed content in full, ask again, and send only what was confirmed.")
    account = _require_account(record.get("account"))
    to, cc, bcc = (_addresses(record.get(f), f) for f in ("to", "cc", "bcc"))
    _require_recipients(to, cc, bcc)

    dropped = [k for k in record if k not in _SEND_FIELDS]
    out = {"kind": kind, "account": account, "to": to, "cc": cc}
    if bcc:
        out["bcc"] = bcc
    out["subject"] = _one_line(record.get("subject"), "subject")
    out["content_sha256"] = content
    out["confirmed"] = {"at": at, "by": "researcher", "shown_sha256": shown}
    out["connector_result"] = _scalars(record.get("connector_result"), "connector_result", dropped)
    out["includes_ideas"] = _str_list(record.get("includes_ideas"), "includes_ideas")
    out["includes_drafts"] = _str_list(record.get("includes_drafts"), "includes_drafts")
    attachments = _str_list(record.get("attachments"), "attachments")
    if attachments:
        out["attachments"] = attachments
    for key in ("thread_id", "project", "team"):
        value = _one_line(record.get(key), key)
        if value:
            out[key] = value[:_SCALAR_MAX]
    if record.get("event") is not None:
        out["event"] = _scalars(record.get("event"), "event", dropped, one_line=True)
    return out, dropped


def read_sent(paths) -> tuple[list[dict], int]:
    """(records oldest first, unreadable line count). A missing log is an empty one."""
    try:
        text = read_text(paths.sent_log)
    except FileNotFoundError:
        return [], 0
    rows, bad = [], 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            bad += 1
    return rows, bad


def log_send(paths, record: dict, warn=None) -> dict:
    """Check one send record and append it to `logs/sent.jsonl` with the time. Refused: nothing written."""
    out, dropped = validate_send(record)
    existing, _ = read_sent(paths)
    for row in existing:
        c = row.get("confirmed") or {}
        if c.get("at") == out["confirmed"]["at"] and c.get("shown_sha256") == out["confirmed"]["shown_sha256"]:
            _refuse("CONFIRMATION_USED",
                    f"This yes was already used for a send logged at {row.get('logged_at', '?')}.",
                    "One yes covers one send. If this is the same send, it is logged already; "
                    "otherwise show the content again and ask.")
    if not out["connector_result"] and warn:
        warn("No connector result was recorded; put the message or event id in `connector_result`.")
    if dropped and warn:
        warn("Not logged (the send log keeps no message content): " + ", ".join(sorted(set(dropped))) + ".")
    line = {"logged_at": now_iso(), **out}
    append_jsonl(paths.sent_log, line)
    return line


def _view_sent(row: dict) -> dict:
    """A logged send as shown to an agent: free text cleaned."""
    out = dict(row)
    for key in ("subject", "account", "project", "team", "thread_id"):
        if isinstance(out.get(key), str):
            out[key] = clean(out[key], _SCALAR_MAX)
    for key in ("to", "cc", "bcc"):
        if isinstance(out.get(key), list):
            out[key] = [clean(str(a), 320) for a in out[key]]
    return out


def sent(paths, limit: int = 50, since: str | None = None, kind: str | None = None,
         project: str | None = None, team: str | None = None, warn=None) -> dict:
    """What was sent, newest first."""
    if limit is not None and limit < 0:
        raise UsageError("--limit cannot be negative.", "Use --limit 50.")
    if kind and kind not in SEND_KINDS:
        raise UsageError(f"{clean(kind, 40)!r} is not a kind of send.", f"Use one of: {', '.join(SEND_KINDS)}.")
    since = _day(since) if since else None
    rows, bad = read_sent(paths)
    if bad and warn:
        warn(f"{bad} line(s) of {paths.sent_log.name} could not be read and were skipped.")
    rows = [r for r in reversed(rows)
            if (not since or str(r.get("logged_at", ""))[:10] >= since)
            and (not kind or r.get("kind") == kind)
            and (not project or r.get("project") == project)
            and (not team or r.get("team") == team)]
    page = rows[:limit] if limit is not None else rows
    return {"total": len(rows), "sent": [_view_sent(r) for r in page]}


# -- records: teams, people and the projects they link to --------------------------

def _list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, int)):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v or "").strip()]


def _union(*lists) -> list[str]:
    out: list[str] = []
    for items in lists:
        for item in items:
            if item not in out:
                out.append(item)
    return out


def _read_folder(folder: Path, warn=None) -> list[tuple[Path, dict, str]]:
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.md")):
        try:
            meta, body = read_record(path)
        except (BadRecord, OSError, UnicodeDecodeError) as exc:
            if warn:
                warn(f"Skipped {path.name}: {getattr(exc, 'message', exc)}")
            continue
        out.append((path, meta, body))
    return out


def _projects(paths, warn=None) -> dict[str, dict]:
    """Project records by slug (front matter only)."""
    out: dict[str, dict] = {}
    if not paths.projects.is_dir():
        return out
    for folder in sorted(p for p in paths.projects.iterdir() if p.is_dir()):
        record = folder / "project.md"
        if not record.is_file():
            continue
        try:
            meta, _ = read_record(record)
        except (BadRecord, OSError, UnicodeDecodeError) as exc:
            if warn:
                warn(f"Skipped project {folder.name}: {getattr(exc, 'message', exc)}")
            continue
        out[folder.name] = meta
    return out


def _teams(paths, warn=None) -> dict[str, tuple[dict, str, Path]]:
    out = {}
    for path, meta, body in _read_folder(paths.teams, warn):
        tid = str(meta.get("id") or path.stem).strip()
        out[tid] = (meta, body, path)
    return out


def _people(paths, warn=None) -> dict[str, tuple[dict, Path]]:
    return {path.stem: (meta, path) for path, meta, _ in _read_folder(paths.people, warn)}


def _team_links(paths, warn=None):
    """Per team: its project slugs and people slugs, from both sides of each link."""
    teams = _teams(paths, warn)
    people = _people(paths, warn)
    projects = _projects(paths, warn)
    links = {}
    for tid, (meta, _, _) in teams.items():
        linked = [s for s, pm in projects.items() if tid in _list(pm.get("team"))]
        members = [s for s, (pm, _) in people.items() if tid in _list(pm.get("teams"))]
        links[tid] = {"projects": _union(_list(meta.get("projects")), linked),
                      "people": _union(_list(meta.get("people")), members)}
    return teams, people, projects, links


def _team_id(raw: str, warn=None) -> str:
    if not str(raw or "").strip():
        raise UsageError("The team id is empty.", "Give a short id such as `vision-lab`.")
    tid = slug(raw, 40)
    if tid != str(raw).strip() and warn:
        warn(f"The team id is stored as {tid}.")
    return tid


def _project_view(slug_: str, projects: dict) -> dict:
    meta = projects.get(slug_)
    if meta is None:
        return {"slug": slug_, "missing": True}
    return {"slug": slug_, "title": clean(meta.get("title"), 200), "stage": clean(str(meta.get("stage") or ""), 40),
            "deadline": clean(str(meta.get("deadline") or ""), 40) or None}


def add_team(paths, raw_id: str, name: str, projects=(), warn=None) -> dict:
    tid = _team_id(raw_id, warn)
    name = clean(name, 120)
    if not name:
        raise UsageError("The team has no name.", 'Pass --name "Vision Lab".')
    project_slugs = []
    known = _projects(paths)
    for p in projects or ():
        s = slug(p, 48)
        if s not in known and warn:
            warn(f"There is no project record {s} yet; the link is kept.")
        project_slugs.append(s)
    path = paths.teams / f"{tid}.md"
    created = not path.exists()
    meta, body = ({}, "") if created else read_record(path)
    meta = {"id": tid, "name": name, "projects": _union(_list(meta.get("projects")), project_slugs),
            "people": _list(meta.get("people")), **{k: v for k, v in meta.items()
                                                    if k not in ("id", "name", "projects", "people")}}
    write_record(path, meta, body)
    out = show_team(paths, tid)
    out["created"] = created
    return out


def list_teams(paths, warn=None) -> dict:
    teams, _, _, links = _team_links(paths, warn)
    return {"teams": [{"id": tid, "name": clean(meta.get("name"), 120), **links[tid]}
                      for tid, (meta, _, _) in sorted(teams.items())]}


def show_team(paths, raw_id: str, warn=None) -> dict:
    tid = slug(raw_id, 40)
    teams, people, projects, links = _team_links(paths, warn)
    if tid not in teams:
        raise NotFound(f"There is no team {clean(raw_id, 60)!r}.",
                       "List teams with `brutal-scholar collab team list`, or add one with "
                       "`brutal-scholar collab team add <id> --name <name>`.")
    meta, body, path = teams[tid]
    members = []
    for s in links[tid]["people"]:
        pm = people.get(s, ({}, None))[0]
        members.append({"slug": s, "name": clean(pm.get("name"), 120), "email": clean(pm.get("email"), 320)}
                       if s in people else {"slug": s, "missing": True})
    return {"id": tid, "name": clean(meta.get("name"), 120), "notes": clean(body, 2000),
            "people": members, "projects": [_project_view(s, projects) for s in links[tid]["projects"]],
            "path": path.as_posix()}


def _check_email(email: str) -> str:
    email = str(email or "").strip()
    if not _EMAIL.match(email) or len(email) > 320:
        raise UsageError(f"{clean(email, 80)!r} is not an email address.", "Give the address as name@domain.")
    return email


def _person_slug(paths, email: str, people: dict) -> str:
    local, _, domain = email.partition("@")
    candidates = [slug(local, 40), slug(f"{local} {domain.split('.')[0]}", 40)]
    base = candidates[-1]
    candidates += [f"{base}-{n}" for n in range(2, 100)]
    for c in candidates:
        if c not in people:
            return c
    raise UsageError("Too many people share this address's name.", "Rename one of the files in collab/people.")


def add_person(paths, email: str, name: str, teams=(), warn=None) -> dict:
    email = _check_email(email)
    name = clean(name, 120)
    if not name:
        raise UsageError("The person has no name.", 'Pass --name "Ada Lovelace".')
    known_teams = _teams(paths, warn)
    team_ids = []
    for t in teams or ():
        tid = slug(t, 40)
        if tid not in known_teams:
            raise NotFound(f"There is no team {clean(t, 60)!r}.",
                           f"Add it first: `brutal-scholar collab team add {tid} --name <name>`.")
        team_ids.append(tid)
    people = _people(paths, warn)
    found = next((s for s, (m, _) in people.items() if str(m.get("email", "")).casefold() == email.casefold()), None)
    created = found is None
    pslug = found or _person_slug(paths, email, people)
    path = paths.people / f"{pslug}.md"
    meta, body = ({}, "") if created else read_record(path)
    meta = {"email": email, "name": name, "teams": _union(_list(meta.get("teams")), team_ids),
            **{k: v for k, v in meta.items() if k not in ("email", "name", "teams")}}
    write_record(path, meta, body)
    for tid in team_ids:                      # keep the team's own list in step
        tmeta, tbody, tpath = known_teams[tid]
        members = _list(tmeta.get("people"))
        if pslug not in members:
            tmeta = dict(tmeta)
            tmeta["people"] = members + [pslug]
            write_record(tpath, tmeta, tbody)
    return {"slug": pslug, "email": email, "name": name, "teams": meta["teams"], "created": created,
            "path": path.as_posix()}


def list_people(paths, team: str | None = None, warn=None) -> dict:
    teams, people, _, links = _team_links(paths, warn)
    tid = slug(team, 40) if team else None
    if tid and tid not in teams:
        raise NotFound(f"There is no team {clean(team, 60)!r}.", "List teams with `brutal-scholar collab team list`.")
    out = []
    for s, (meta, _) in sorted(people.items()):
        member_of = _union(_list(meta.get("teams")), [t for t, link in links.items() if s in link["people"]])
        if tid and tid not in member_of:
            continue
        projects = _union(*(links[t]["projects"] for t in member_of if t in links))
        out.append({"slug": s, "email": clean(meta.get("email"), 320), "name": clean(meta.get("name"), 120),
                    "teams": member_of, "projects": projects})
    return {"people": out}


# -- what the skills produce: meeting docs, digests, drafts, the triage list ---------

def doc_path(paths, kind: str, day: str, title: str | None = None, period: str | None = None,
             team: str | None = None) -> Path:
    folder = paths.collab / DOC_FOLDERS[kind]
    if kind == "digest":
        name = f"{day}-{period}" + (f"-{slug(team, 30)}" if team else "")
    else:
        name = f"{day}-{slug(title, 40)}"
    return folder / f"{name}.md"


def save_doc(paths, kind: str, body: str, *, title: str | None = None, day: str | None = None,
             projects=(), team: str | None = None, period: str | None = None, thread: str | None = None,
             warn=None) -> dict:
    """Write one meeting doc, digest or reply draft. Saving the same one again replaces its text."""
    if kind not in DOC_KINDS:
        raise UsageError(f"{clean(kind, 40)!r} is not a kind of doc.", f"Use one of: {', '.join(DOC_KINDS)}.")
    day = _day(day)
    text = normalize_text(body)
    if text.startswith("---"):
        _, text = split_front_matter(text)
        text = text.rstrip("\n")
    if not text.strip():
        raise UsageError("The text to save is empty.", "Pass the doc's text on standard input.")
    title = clean(title, 200)
    if kind == "digest":
        if period not in PERIODS:
            raise UsageError("A digest needs --period daily or --period weekly.", "Pass --period weekly.")
        title = title or (f"{period.capitalize()} digest" + (f" for {team}" if team else ""))
    elif not title:
        raise UsageError(f"A {kind} needs a title.", f'Pass --title "<what the {kind} is about>".')
    if thread and not _THREAD.match(thread):
        raise UsageError("The thread id has characters a thread id does not.", "Pass the id the connector gave.")
    team_id = slug(team, 40) if team else None
    path = doc_path(paths, kind, day, title, period, team_id)
    created = not path.exists()
    old = {} if created else read_record(path)[0]
    meta = {"kind": kind, "title": title, "date": day, "projects": [slug(p, 48) for p in projects or ()],
            "team": team_id}
    if kind == "digest":
        meta["period"] = period
    if kind == "draft":
        meta["thread"] = thread or None
    meta["created"] = old.get("created") or now_iso()
    meta["updated"] = now_iso()
    write_record(path, meta, text)
    return {"path": path.as_posix(), "kind": kind, "title": title, "date": day, "created": created}


def _triage_item(raw: dict, dropped: set, warn) -> dict | None:
    if not isinstance(raw, dict):
        return None
    dropped.update(k for k in raw if k not in _TRIAGE_FIELDS)
    thread = str(raw.get("thread_id") or "").strip()
    if not _THREAD.match(thread):
        return None
    item = {"thread_id": thread}
    for key, limit in (("project", 48), ("team", 40), ("person", 48)):
        value = str(raw.get(key) or "").strip()
        if value and value == slug(value, limit):
            item[key] = value
        elif value:
            dropped.add(f"{key} (not a record id)")
            item[key] = None
        else:
            item[key] = None
    since = str(raw.get("waiting_since") or "").strip()[:10]
    item["waiting_since"] = since if _DATE.match(since) else None
    account = str(raw.get("account") or "").strip()
    item["account"] = account if _EMAIL.match(account) else None
    return item


def save_triage(paths, items, day: str | None = None, warn=None) -> dict:
    """The threads waiting on the researcher, as ids and links only, grouped per project and team.

    No subject, sender address, snippet or body is stored: whatever else an item carries is dropped.
    """
    day = _day(day)
    if isinstance(items, dict):
        items = items.get("items")
    if not isinstance(items, list):
        raise UsageError("The triage list is not a JSON list.",
                         'Pass [{"thread_id": ..., "project": ..., "team": ..., "person": ..., '
                         '"waiting_since": ...}] on standard input.')
    dropped: set = set()
    kept, skipped, seen = [], 0, set()
    for raw in items:
        item = _triage_item(raw, dropped, warn)
        if item is None or item["thread_id"] in seen:
            skipped += 1
            continue
        seen.add(item["thread_id"])
        kept.append(item)
    if warn and dropped:
        warn("Not stored (the triage list keeps thread ids and record links only): "
             + ", ".join(sorted(dropped)) + ".")
    if warn and skipped:
        warn(f"{skipped} item(s) had no usable thread id or repeated one, and were skipped.")
    far = "9999-12-31"
    kept.sort(key=lambda i: (i["waiting_since"] or far, i["thread_id"]))
    groups: dict = {}
    for item in kept:
        groups.setdefault((item["project"], item["team"]), []).append(item)
    ordered = sorted(groups.items(), key=lambda kv: (kv[1][0]["waiting_since"] or far, kv[0][0] or "~", kv[0][1] or "~"))
    lines = [f"# Threads waiting on a reply, {day}", "",
             "Thread ids and record links only. Open a thread through the Gmail connector to read it.", ""]
    out_groups = []
    for (project, team), members in ordered:
        lines += [f"## {project or 'no project'} · {team or 'no team'}", "",
                  "| waiting since | thread | person | account |", "|---|---|---|---|"]
        for i in members:
            lines.append(f"| {i['waiting_since'] or '?'} | {i['thread_id']} | {i['person'] or ''} | "
                         f"{i['account'] or ''} |")
        lines.append("")
        out_groups.append({"project": project, "team": team,
                           "threads": [{k: i[k] for k in ("thread_id", "person", "waiting_since", "account")}
                                       for i in members]})
    path = paths.collab / f"triage-{day}.md"
    write_record(path, {"kind": "triage", "date": day, "threads": len(kept), "updated": now_iso()}, "\n".join(lines))
    return {"path": path.as_posix(), "date": day, "threads": len(kept), "groups": out_groups}


def list_docs(paths, kind: str | None = None, team: str | None = None, project: str | None = None,
              since: str | None = None, limit: int = 50, warn=None) -> dict:
    """Saved meeting docs, digests, drafts and triage lists, newest first (front matter only)."""
    kinds = (kind,) if kind else (*DOC_KINDS, "triage")
    if any(k not in (*DOC_KINDS, "triage") for k in kinds):
        raise UsageError(f"{clean(kind, 40)!r} is not a kind of doc.",
                         f"Use one of: {', '.join((*DOC_KINDS, 'triage'))}.")
    if limit < 0:
        raise UsageError("--limit cannot be negative.", "Use --limit 50.")
    since = _day(since) if since else None
    found = []
    for k in kinds:
        if k == "triage":
            files = [(p, m) for p, m, _ in _read_folder(paths.collab, warn) if p.name.startswith("triage-")]
        else:
            files = [(p, m) for p, m, _ in _read_folder(paths.collab / DOC_FOLDERS[k], warn)]
        for path, meta in files:
            day = str(meta.get("date") or path.name[:10])
            projects = _list(meta.get("projects"))
            if (since and day < since) or (team and meta.get("team") != team) or (project and project not in projects):
                continue
            found.append({"kind": k, "date": day, "title": clean(meta.get("title"), 200) or None,
                          "team": meta.get("team"), "projects": projects, "path": path.as_posix()})
    found.sort(key=lambda d: (d["date"], d["path"]), reverse=True)
    return {"total": len(found), "docs": found[:limit]}
