"""Venue facts, the deadline watch list and venue briefs. WORKSTREAM B owns this file.

Where each fact comes from (ticket #18):

* ccfddl (`allconf.json`, `allacc.json`, MIT): main-track deadlines with their
  timezone, conference dates and place, CCF / CORE / THCPL ranks, the dblp key,
  and acceptance rates, each with the URL it was taken from. Cached for 7 days
  in `DataPaths.venue_cache`. ccfddl fills 23:59:59 and AoE when a venue gave no
  time, and it overwrites an extended deadline with no marker, so the watch list
  keeps its own history and every date is to be confirmed on the venue's page.
* dblp SPARQL (through workstream A's client): accepted papers by stream and year.
* The venue's own pages, read by the skills: policies, formats, fees, camera-ready
  and rebuttal dates. Nothing here guesses them, and nothing computes odds.

The watch list (`venues/watch.json`) is read directly by the morning brief and the
board, so its format is fixed:

    {"schema": 1, "venues": [{"key", "year", "title", "dates": {name: "YYYY-MM-DD"},
      "timezone", "link", "sources": {name: url}, "updated"}]}

A date that is not known is absent, never null. Every change to a date is one line
in `venues/watch-history.jsonl`: {"at", "key", "year", "name", "old", "new",
"kind": added|extended|moved-earlier|set, "source"}.
"""
from __future__ import annotations

import calendar
import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from .errors import BSError, NotFound, UsageError
from .fsutil import append_jsonl, read_json, read_text, write_json_atomic, write_text_atomic
from .safety import NAME_MAX, TITLE_MAX, clean

CONF_URL = "https://ccfddl.com/conference/allconf.json"
ACC_URL = "https://ccfddl.com/conference/allacc.json"
REPO_URL = "https://github.com/ccfddl/ccf-deadlines"
LICENCE = "MIT (ccfddl/ccf-deadlines)"
CACHE_DAYS = 7
BRIEF_MAX_AGE_DAYS = 120
WATCH_SCHEMA = 1

DATE_NAMES = ("abstract", "paper", "rebuttal", "notification", "camera_ready", "conference_start", "conference_end")
# Rebuttal and camera-ready dates come only from the venue's page (`watch set`): ccfddl rarely has
# them, and the ones it has could not all be confirmed (venue-sources.md).
FROM_CCFDDL = ("abstract", "paper", "notification", "conference_start", "conference_end")
_TIMELINE = (("abstract_deadline", "abstract"), ("deadline", "paper"), ("rebuttal_deadline", "rebuttal"),
             ("decision_deadline", "notification"))

CORE_ORDER = {"A*": 4, "A": 3, "B": 2, "C": 1}
CCF_ORDER = {"A": 3, "B": 2, "C": 1}
CONSTRAINT_KEYS = ("within_days", "rank_floor", "ccf_floor", "virtual_required", "open_access", "max_fee_usd")
# Hosts whose acceptance numbers are second-hand: aggregators, personal repositories, social posts.
SECONDARY_HOSTS = ("csconfstats.xoveexu.com", "github.com", "x.com", "twitter.com", "linkedin.com",
                   "papercopilot.com", "zhihu.com", "openreview.net")
_VIRTUAL = re.compile(r"\b(virtual|online|hybrid)\b", re.I)
_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")

DATE_NOTE = ("Dates are ccfddl's. Confirm each one on the venue's own dates page before relying on it: "
             "ccfddl writes 23:59:59 and AoE when the venue gave no time, and overwrites an extended "
             "deadline without a marker.")
RATE_NOTE = ("Acceptance rates are published counts with their source. Official sources disagree on "
             "denominators and tracks; never merge two sources, and never read a rate as anyone's odds.")


class VenueDataUnavailable(BSError):
    code = "VENUE_DATA_UNAVAILABLE"


def now_date() -> date:
    """Today (tests replace this)."""
    return date.today()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def make_transport(paths, config):
    """The real transport (tests replace this with a replay)."""
    from .http import HttpTransport
    return HttpTransport(paths, config=config)


def _alnum(text) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def _http_url(text) -> bool:
    return _host(text) != "" and str(text).lower().startswith(("http://", "https://"))


# --------------------------------------------------------------------------- dates


_DAY = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})")
_MONTHS = {name.lower()[:3]: i for i, name in enumerate(calendar.month_name) if name}
_SPAN = re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
                   r"(?:\s*(?:-|–|—|to)\s*(?:([A-Za-z]{3,9})\.?\s+)?(\d{1,2}))?")


def parse_day(value) -> date | None:
    """`2026-09-25 23:59:59` or `2026-09-25` as a date; None for TBD or anything else."""
    m = _DAY.match(str(value or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _month(word: str | None) -> int | None:
    return _MONTHS.get((word or "").lower()[:3]) if word and word.lower()[:3] in _MONTHS else None


def conference_days(text, opening=None) -> tuple[date | None, date | None]:
    """(first day, last day) from ccfddl's free-text `date`, such as "April 26-28, 2027" or
    "December 8-10 (Sydney), December 9-11 (Atlanta and Paris), 2026". None for what it cannot read."""
    text = str(text or "")
    years = [int(y) for y in re.findall(r"\b(20\d{2})\b", text)]
    spans = [m for m in _SPAN.finditer(text) if _month(m.group(1))]
    fallback = parse_day(opening)
    if not years or not spans:
        return fallback, None
    first, last = spans[0], spans[-1]
    try:
        start = date(years[0], _month(first.group(1)), int(first.group(2)))
        if last.group(4):
            end_month = _month(last.group(3)) or _month(last.group(1))
            end = date(years[-1], end_month, int(last.group(4)))
        else:
            end = date(years[-1], _month(last.group(1)), int(last.group(2)))
    except (TypeError, ValueError):
        return fallback, None
    if end < start:
        end = None
    return start, end


def _round(item: dict) -> dict:
    """One timeline item (a submission round) with ccfddl's own times kept."""
    out: dict = {}
    for src, name in _TIMELINE:
        value = item.get(src)
        if value is None:
            continue
        if str(value).strip().upper() == "TBD":
            out[name] = "TBD"
        elif parse_day(value):
            out[name] = clean(str(value), 40)
    if item.get("comment"):
        out["comment"] = clean(item["comment"], 200)
    return out


def edition_dates(conf: dict) -> dict:
    """The watch-list dates ccfddl gives for one edition: the first round only, as YYYY-MM-DD."""
    timeline = [t for t in (conf.get("timeline") or []) if isinstance(t, dict)]
    first = timeline[0] if timeline else {}
    out: dict = {}
    for src, name in _TIMELINE:
        if name in FROM_CCFDDL:
            day = parse_day(first.get(src))
            if day:
                out[name] = day.isoformat()
    start, end = conference_days(conf.get("date"), conf.get("opening"))
    if start:
        out["conference_start"] = start.isoformat()
    if end:
        out["conference_end"] = end.isoformat()
    return out


# --------------------------------------------------------------------------- ccfddl data


def _valid_conf(data) -> bool:
    return isinstance(data, list) and any(isinstance(s, dict) and s.get("title") and isinstance(s.get("confs"), list)
                                          for s in data)


def _valid_acc(data) -> bool:
    return isinstance(data, list) and all(isinstance(a, dict) for a in data)


def norm_key(text) -> str | None:
    """A venue key that is safe as one folder name: lower-case letters, digits and single dashes,
    at most 40 characters, not a Windows device name. None when `text` cannot become one."""
    from .records import _RESERVED
    k = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return k if _KEY.match(k) and k not in _RESERVED else None


def _key_parts(s: dict) -> list[str]:
    return [p for p in re.split(r"[/\\]+", str(s.get("conference_key") or "")) if p]


def series_id(s: dict) -> str | None:
    """ccfddl's series id (`AI/iclr` -> `iclr`), normalised; None when neither it nor the title gives a safe key.
    ccfddl's files are downloaded data: nothing in them is trusted as a path."""
    parts = _key_parts(s)
    return (norm_key(parts[-1]) if parts else None) or norm_key(s.get("title"))


def _area(s: dict) -> str:
    parts = _key_parts(s)
    return (norm_key(parts[0]) if len(parts) > 1 else None) or norm_key(s.get("sub")) or "x"


class VenueData:
    """ccfddl's two files, keyed. A venue key is ccfddl's series id lower-cased (`iclr`, `nips`);
    an id two areas share gets its area appended (`sec-ds`, `sec-sc`)."""

    def __init__(self, series: list, accept: list, *, fetched_at: str = "", origin: str = "network",
                 age_days: float = 0.0, warnings: list | None = None):
        self.fetched_at = fetched_at
        self.origin = origin
        self.age_days = age_days
        self.warnings = list(warnings or [])
        self.rates: dict[str, list] = {}
        for a in accept or []:
            if isinstance(a, dict) and isinstance(a.get("accept_rates"), list):
                self.rates[str(a.get("conference_key") or a.get("title") or "")] = a["accept_rates"]
        self.by_key: dict[str, dict] = {}
        self.ambiguous: dict[str, list[str]] = {}
        self.skipped = 0
        groups: dict[str, list[dict]] = {}
        for s in series or []:
            if not isinstance(s, dict) or not s.get("title"):
                continue
            sid = series_id(s)
            if sid is None:
                self.skipped += 1
                continue
            groups.setdefault(sid, []).append(s)
        for sid, group in groups.items():
            if len(group) == 1:
                self.by_key[sid] = group[0]
                continue
            keys = []
            for s in group:
                k = norm_key(f"{sid}-{_area(s)}")
                if k is None or k in self.by_key or k in groups:
                    self.skipped += 1
                    continue
                self.by_key[k] = s
                keys.append(k)
            self.ambiguous[sid] = keys
        self.series = list(self.by_key.values())
        self.key_of = {id(s): k for k, s in self.by_key.items()}
        if self.skipped:
            self.warnings.append(f"{self.skipped} ccfddl series were skipped: their ids cannot be made into a safe "
                                 "venue key.")

    def key(self, s: dict) -> str:
        return self.key_of[id(s)]

    def resolve(self, text: str) -> str:
        """The venue key for what the researcher typed: a key, a title (`NeurIPS`) or a dblp key (`kdd`)."""
        t = str(text or "").strip().lower()
        if t in self.by_key:
            return t
        if t in self.ambiguous:
            raise UsageError(f"{clean(text, 60)!r} names more than one venue.", "Use one of: " + ", ".join(
                f"{k} ({clean(self.by_key[k].get('description'), 80)})" for k in self.ambiguous[t]) + ".")
        norm = _alnum(t)
        found = [k for k, s in self.by_key.items()
                 if norm and norm in (_alnum(s.get("title")), _alnum(s.get("dblp")), _alnum(k))]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise UsageError(f"{clean(text, 60)!r} names more than one venue.", "Use one of: " + ", ".join(
                f"{k} ({clean(self.by_key[k].get('description'), 80)})" for k in sorted(found)) + ".")
        raise NotFound(f"ccfddl lists no venue {clean(text, 60)!r}.",
                       "Search with `brutal-scholar venue find <words>`. For a venue ccfddl does not list "
                       "(a journal or a workshop), record its dates with `brutal-scholar venue watch set`.")

    def get(self, text: str) -> tuple[str, dict]:
        k = self.resolve(text)
        return k, self.by_key[k]

    def summary(self) -> dict:
        return {"available": True, "origin": self.origin, "fetched_at": self.fetched_at,
                "age_days": round(self.age_days, 1), "source": CONF_URL, "licence": LICENCE}


def _cache_files(paths) -> tuple[Path, Path, Path]:
    d = paths.venue_cache
    return d / "allconf.json", d / "allacc.json", d / "meta.json"


def _read_cache(paths):
    conf_f, acc_f, meta_f = _cache_files(paths)
    try:
        meta = read_json(meta_f, default=None)
        conf = read_json(conf_f, default=None)
        acc = read_json(acc_f, default=None)
    except (ValueError, OSError):
        return None
    if not isinstance(meta, dict) or not _valid_conf(conf):
        return None
    return meta, conf, (acc if _valid_acc(acc) else [])


def _age(meta: dict) -> float:
    try:
        return max(0.0, (time.time() - float(meta.get("fetched_epoch", 0.0))) / 86400.0)
    except (TypeError, ValueError):
        return float("inf")


def _fetch(transport, url: str, fresh: bool):
    """(parsed JSON or None, why not)."""
    from .http import classify
    kw = {"accept": "application/json", "purpose": "venue: ccfddl data"}
    response = None
    if fresh:
        try:
            response = transport.get(url, max_age=0, **kw)     # past the HTTP layer's own one-day cache
        except TypeError:
            response = None                                    # a transport without max_age (a replay)
    if response is None:
        response = transport.get(url, **kw)
    outcome, reason = classify(response)
    if outcome != "ok":
        return None, (outcome.replace("_", " ") + (f": {reason}" if reason else "")) if outcome else "no answer"
    try:
        return json.loads(response.body.decode("utf-8")), ""
    except (UnicodeDecodeError, ValueError):
        return None, "the answer is not JSON"


def load(paths, get_transport, *, force: bool = False) -> VenueData:
    """ccfddl's data: the cached copy while it is under 7 days old, else fetched again.

    `get_transport` is called only when a request is due. When ccfddl cannot be
    reached, an older cached copy is used with a warning; with no copy at all,
    VenueDataUnavailable is raised.
    """
    cached = _read_cache(paths)
    if cached and not force and _age(cached[0]) < CACHE_DAYS:
        meta, conf, acc = cached
        return VenueData(conf, acc, fetched_at=str(meta.get("fetched_at", "")), origin="cache", age_days=_age(meta))
    transport = get_transport()
    conf, why = _fetch(transport, CONF_URL, force)
    if not _valid_conf(conf):
        why = why or "the answer is not ccfddl's conference list"
        if cached:
            meta, c, a = cached
            age = _age(meta)
            return VenueData(c, a, fetched_at=str(meta.get("fetched_at", "")), origin="stale-cache", age_days=age,
                             warnings=[f"ccfddl could not be reached ({why}); using the copy fetched "
                                       f"{str(meta.get('fetched_at', ''))[:10]} ({int(age)} days old)."])
        raise VenueDataUnavailable(f"ccfddl's venue data could not be fetched ({why}), and no copy is cached.",
                                   "Check the connection, then run `brutal-scholar venue refresh`. With the data "
                                   "folder set to offline, venue data cannot be fetched.")
    warnings = []
    acc, why_acc = _fetch(transport, ACC_URL, force)
    conf_f, acc_f, meta_f = _cache_files(paths)
    if _valid_acc(acc):
        write_text_atomic(acc_f, json.dumps(acc, ensure_ascii=False))
    else:
        acc = cached[2] if cached else []
        warnings.append(f"ccfddl's acceptance rates could not be fetched ({why_acc or 'not a list'}); "
                        + ("the cached ones are shown." if acc else "none are shown."))
    write_text_atomic(conf_f, json.dumps(conf, ensure_ascii=False))
    stamp = now_iso()
    write_json_atomic(meta_f, {"fetched_at": stamp, "fetched_epoch": time.time(), "sources": [CONF_URL, ACC_URL],
                               "licence": LICENCE})
    return VenueData(conf, acc, fetched_at=stamp, origin="network", age_days=0.0, warnings=warnings)


def refresh(paths, get_transport, *, force: bool = False) -> tuple[dict, list[str]]:
    """(what is cached now, warnings)."""
    data = load(paths, get_transport, force=force)
    editions = sum(len(s.get("confs") or []) for s in data.series)
    return {**data.summary(), "series": len(data.series), "editions": editions, "skipped": data.skipped,
            "series_with_acceptance_rates": len(data.rates), "cache": paths.venue_cache.as_posix(),
            "max_age_days": CACHE_DAYS, "note": DATE_NOTE}, data.warnings


# --------------------------------------------------------------------------- one venue


def ranks(s: dict) -> dict:
    r = s.get("rank") if isinstance(s.get("rank"), dict) else {}
    return {k: clean(str(r.get(k) or "N"), 12) for k in ("ccf", "core", "thcpl")}


def stream_key(s: dict) -> str:
    """dblp's stream for a series, from ccfddl's `dblp` field: `iclr` -> `conf/iclr`."""
    d = str(s.get("dblp") or "").strip().strip("/")
    if not d:
        return ""
    return d if "/" in d else f"conf/{d}"


def source_url(s: dict) -> str:
    """The page the ccfddl facts for this series come from."""
    ck = str(s.get("conference_key") or "")
    if not re.fullmatch(r"[A-Za-z]{1,8}/[A-Za-z0-9&_-]{1,60}", ck):
        return CONF_URL
    return f"{REPO_URL}/blob/main/conference/{urllib.parse.quote(ck, safe='/')}.yml"


def is_ccfddl_source(url) -> bool:
    u = str(url or "").lower()
    return _host(u) == "ccfddl.com" or u.startswith(REPO_URL.lower())


def _source_type(url) -> str:
    host = _host(url)
    if not host:
        return "none"
    if any(host == h or host.endswith("." + h) for h in SECONDARY_HOSTS):
        return "secondary"
    return "venue-or-publisher"


def acceptance(data: VenueData, s: dict) -> list[dict]:
    """Published acceptance numbers, oldest first, each with its counts and source. Never an estimate."""
    out = []
    for r in data.rates.get(str(s.get("conference_key") or s.get("title") or ""), []):
        if not isinstance(r, dict):
            continue
        sub, acc, rate = r.get("submitted"), r.get("accepted"), r.get("rate")
        if not isinstance(rate, (int, float)) and isinstance(sub, int) and isinstance(acc, int) and sub > 0:
            rate = acc / sub
        out.append({"year": r.get("year"), "submitted": sub, "accepted": acc,
                    "rate_percent": round(rate * 100, 1) if isinstance(rate, (int, float)) else None,
                    "source": clean(r.get("source"), 300) or None, "source_type": _source_type(r.get("source"))})
    return sorted(out, key=lambda x: x["year"] or 0)


def _editions(s: dict) -> list[dict]:
    return sorted((c for c in (s.get("confs") or []) if isinstance(c, dict) and isinstance(c.get("year"), int)),
                  key=lambda c: c["year"])


def current_edition(s: dict, today: date) -> dict | None:
    """The first edition that has not ended yet, else the latest."""
    eds = _editions(s)
    for c in eds:
        start, end = conference_days(c.get("date"), c.get("opening"))
        last = end or start
        if last is None or last >= today:
            return c
    return eds[-1] if eds else None


def turnaround(conf: dict) -> dict | None:
    """Days from the paper deadline to the decision, both from ccfddl's first round."""
    timeline = [t for t in (conf.get("timeline") or []) if isinstance(t, dict)]
    if not timeline:
        return None
    paper, decision = parse_day(timeline[0].get("deadline")), parse_day(timeline[0].get("decision_deadline"))
    if not paper or not decision or decision < paper:
        return None
    return {"days": (decision - paper).days, "how": "ccfddl's decision date minus its paper deadline"}


def next_deadline(s: dict, today: date) -> dict | None:
    """The next round still open: its first date (abstract registration, else the paper) is today or later."""
    best = None
    for c in _editions(s):
        for t in c.get("timeline") or []:
            if not isinstance(t, dict):
                continue
            abstract, paper = parse_day(t.get("abstract_deadline")), parse_day(t.get("deadline"))
            first = abstract or paper
            if first is None or first < today:
                continue
            if best is None or first < best[0]:
                best = (first, c, t, abstract, paper)
    if best is None:
        return None
    first, c, t, abstract, paper = best
    out = {"year": c["year"], "name": "abstract" if abstract else "paper", "date": first.isoformat(),
           "days_left": (first - today).days, "timezone": clean(c.get("timezone"), 20) or "unknown",
           "link": clean(c.get("link"), 300) or None}
    if abstract:
        out["abstract"] = abstract.isoformat()
    if paper:
        out["paper"] = paper.isoformat()
    if t.get("comment"):
        out["round"] = clean(t["comment"], 120)
    return out


def _edition_view(c: dict) -> dict:
    start, end = conference_days(c.get("date"), c.get("opening"))
    place = clean(c.get("place"), 160)
    return {"year": c["year"], "link": clean(c.get("link"), 300) or None,
            "timezone": clean(c.get("timezone"), 20) or "unknown", "date": clean(c.get("date"), 120) or None,
            "place": place or None, "virtual_option": "listed" if _VIRTUAL.search(place) else "unknown",
            "conference_start": start.isoformat() if start else None,
            "conference_end": end.isoformat() if end else None,
            "rounds": [_round(t) for t in (c.get("timeline") or []) if isinstance(t, dict)],
            "turnaround": turnaround(c)}


def series_row(data: VenueData, s: dict) -> dict:
    eds = _editions(s)
    return {"key": data.key(s), "title": clean(s.get("title"), NAME_MAX), "description": clean(s.get("description"), 200),
            "sub": clean(s.get("sub"), 12), **ranks(s), "dblp": clean(s.get("dblp"), 60) or None,
            "latest_year": eds[-1]["year"] if eds else None}


def find(data: VenueData, text: str, limit: int = 50) -> dict:
    """Series whose key, title or description holds every word of `text`. Exact names first."""
    words = [w for w in re.findall(r"[a-z0-9*]+", str(text or "").lower()) if w]
    if not words:
        raise UsageError("Nothing to look for.", "Give part of a venue's name, such as `neurips` or `data mining`.")
    norm = _alnum(text)
    hits = []
    for key, s in data.by_key.items():
        title, desc = str(s.get("title") or "").lower(), str(s.get("description") or "").lower()
        hay = " ".join((key, title, desc, str(s.get("dblp") or "").lower()))
        if not all(w in hay for w in words):
            continue
        if norm in (_alnum(key), _alnum(title), _alnum(s.get("dblp"))):
            tier = 0
        elif _alnum(title).startswith(norm) or key.startswith(norm):
            tier = 1
        elif all(w in title for w in words):
            tier = 2
        else:
            tier = 3
        hits.append((tier, -CORE_ORDER.get(ranks(s)["core"], 0), title, s))
    hits.sort(key=lambda h: h[:3])
    return {"query": clean(text, 120), "total": len(hits),
            "matches": [series_row(data, h[3]) for h in hits[:limit]], "truncated": len(hits) > limit}


def show(data: VenueData, text: str, year: int | None, today: date, paths=None) -> tuple[dict, list[str]]:
    """(the venue's facts, warnings)."""
    key, s = data.get(text)
    warnings = []
    eds = _editions(s)
    if year is not None:
        chosen = next((c for c in eds if c["year"] == year), None)
        if chosen is None:
            warnings.append(f"ccfddl has no {year} edition of {clean(s.get('title'), 60)}; it lists "
                            + (", ".join(str(c["year"]) for c in eds) or "none") + ".")
    else:
        chosen = current_edition(s, today)
    out = {**series_row(data, s), "years": [c["year"] for c in eds],
           "edition": _edition_view(chosen) if chosen else None,
           "next_deadline": next_deadline(s, today),
           "dblp_stream": stream_key(s) or None,
           "acceptance": acceptance(data, s),
           "sources": {"ccfddl": source_url(s), "data": CONF_URL, "acceptance_data": ACC_URL, "licence": LICENCE,
                       "fetched_at": data.fetched_at},
           "notes": [DATE_NOTE, RATE_NOTE,
                     "Policies, page limits, formats, fees, rebuttal and camera-ready dates are not in ccfddl: "
                     "read them on the venue's own pages."]}
    if paths is not None:
        brief_year = year if year is not None else (chosen["year"] if chosen else None)
        out["brief"] = brief_info(paths, data, key, brief_year, "", today) if brief_year else None
    return out, warnings


# --------------------------------------------------------------------------- the filter


def merge_constraints(configured: dict | None, flags: dict) -> tuple[dict, list[str]]:
    """Config.venue_constraints with the command's flags on top (a flag that was given wins)."""
    warnings = []
    merged: dict = {}
    for k, v in (configured or {}).items():
        if k in CONSTRAINT_KEYS:
            merged[k] = v
        else:
            warnings.append(f"venue_constraints has an unknown key {clean(k, 40)!r}; it was ignored.")
    for k, v in flags.items():
        if v is not None and v is not False:
            merged[k] = v
    if merged.get("rank_floor") is not None and str(merged["rank_floor"]).upper() not in CORE_ORDER:
        warnings.append(f"rank_floor {merged['rank_floor']!r} is not one of A*, A, B, C; it was ignored.")
        merged.pop("rank_floor")
    if merged.get("ccf_floor") is not None and str(merged["ccf_floor"]).upper() not in CCF_ORDER:
        warnings.append(f"ccf_floor {merged['ccf_floor']!r} is not one of A, B, C; it was ignored.")
        merged.pop("ccf_floor")
    if merged.get("within_days") is not None:
        try:
            merged["within_days"] = int(merged["within_days"])
        except (TypeError, ValueError):
            warnings.append(f"within_days {merged['within_days']!r} is not a number; it was ignored.")
            merged.pop("within_days")
    return {k: v for k, v in merged.items() if v is not None}, warnings


def filter_venues(data: VenueData, constraints: dict, today: date, *, field_code: str | None = None,
                  limit: int = 60) -> dict:
    """The venues that pass every hard constraint ccfddl can check, soonest deadline first.

    Fees, open access and (mostly) the virtual option are not in ccfddl: a fee or
    open-access constraint is listed as unchecked, never guessed.
    """
    within = constraints.get("within_days")
    core_floor = CORE_ORDER.get(str(constraints.get("rank_floor") or "").upper())
    ccf_floor = CCF_ORDER.get(str(constraints.get("ccf_floor") or "").upper())
    virtual = bool(constraints.get("virtual_required"))
    fields = {f.strip().upper() for f in str(field_code or "").split(",") if f.strip()}
    passing, excluded = [], {}

    def out(reason):
        excluded[reason] = excluded.get(reason, 0) + 1

    for key, s in data.by_key.items():
        r = ranks(s)
        if fields and str(s.get("sub") or "").upper() not in fields:
            out("not in field " + ",".join(sorted(fields)))
            continue
        if core_floor and CORE_ORDER.get(r["core"].upper(), 0) < core_floor:
            out(f"CORE rank below {constraints['rank_floor']} (or unranked in ccfddl)")
            continue
        if ccf_floor and CCF_ORDER.get(r["ccf"].upper(), 0) < ccf_floor:
            out(f"CCF rank below {constraints['ccf_floor']} (or unranked in ccfddl)")
            continue
        nd = next_deadline(s, today)
        if within is not None and (nd is None or nd["days_left"] > within):
            out(f"no open deadline within {within} days")
            continue
        edition = next((c for c in _editions(s) if nd and c["year"] == nd["year"]), None) or current_edition(s, today)
        place = clean((edition or {}).get("place"), 160)
        if virtual and not _VIRTUAL.search(place):
            out("no virtual option known (ccfddl's place does not say virtual, online or hybrid)")
            continue
        rates = acceptance(data, s)
        passing.append({**series_row(data, s), "next_deadline": nd,
                        "edition": {"year": edition["year"], "place": place or None,
                                    "date": clean(edition.get("date"), 120) or None,
                                    "link": clean(edition.get("link"), 300) or None} if edition else None,
                        "virtual_option": "listed" if _VIRTUAL.search(place) else "unknown",
                        "acceptance_latest": rates[-1] if rates else None,
                        "turnaround": turnaround(edition) if edition else None,
                        "fee_usd": "unknown", "open_access": "unknown",
                        "source": source_url(s)})
    passing.sort(key=lambda v: (v["next_deadline"]["date"] if v["next_deadline"] else "9999",
                                -CORE_ORDER.get(v["core"], 0), v["title"]))
    unchecked = []
    if constraints.get("max_fee_usd") is not None:
        unchecked.append({"constraint": "max_fee_usd", "value": constraints["max_fee_usd"],
                          "why": "ccfddl has no fees; read each venue's registration page"})
    if constraints.get("open_access"):
        unchecked.append({"constraint": "open_access", "value": constraints["open_access"],
                          "why": "ccfddl has no open-access data; read each venue's publication terms"})
    return {"today": today.isoformat(), "constraints": constraints, "field": sorted(fields) or None,
            "total_passing": len(passing), "venues": passing[:limit], "truncated": len(passing) > limit,
            "excluded": excluded, "unchecked": unchecked, "notes": [DATE_NOTE, RATE_NOTE]}


# --------------------------------------------------------------------------- venue briefs


def canonical_key(data: VenueData | None, text: str) -> tuple[str, bool]:
    """(key, listed in ccfddl). A venue ccfddl does not list keeps the key as typed, if it is a safe name."""
    if data is not None:
        try:
            return data.resolve(text), True
        except NotFound:
            pass
    return check_key(text), False


def check_key(text) -> str:
    """The key as typed, lower-cased, if it is safe as a folder name; a usage error otherwise."""
    from .records import _RESERVED
    k = str(text or "").strip().lower()
    if not _KEY.match(k) or k in _RESERVED:
        raise UsageError(f"{clean(text, 60)!r} is not a usable venue key.",
                         "Use lower-case letters, digits and dashes (at most 40), such as `tmlr` or `neurips-ws-xai`.")
    return k


def check_track(text) -> str:
    from .records import _RESERVED
    t = str(text or "").strip().lower()
    if t and (not _KEY.match(t) or t in _RESERVED):
        raise UsageError(f"{clean(text, 60)!r} is not a usable track name.",
                         "Use a short name of lower-case letters, digits and dashes, such as `main` or "
                         "`datasets-benchmarks`.")
    return t


def check_year(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1900 <= value <= 2100:
        raise UsageError(f"{clean(str(value), 20)!r} is not a usable year.", "Give the edition's year, such as 2027.")
    return value


def brief_path(paths, key: str, year: int, track: str = "") -> Path:
    """venues/<key>/<year>[-<track>]/brief.md. Every part is checked, and the result must lie inside venues/."""
    key, year, track = check_key(key), check_year(year), check_track(track)
    path = paths.venues / key / (f"{year}-{track}" if track else str(year)) / "brief.md"
    root = paths.venues.resolve()
    if not path.resolve().is_relative_to(root):
        raise UsageError(f"The brief's path would leave the venues folder ({key!r}, {track!r}).",
                         "Use a plain venue key and track name.")
    return path


def brief_info(paths, data: VenueData | None, text: str, year: int, track: str, today: date) -> dict:
    """Where the brief for this venue, year and track lives, and whether it should be (re)written."""
    from .records import BadRecord, read_record
    key, listed = canonical_key(data, text)
    path = brief_path(paths, key, year, track)
    newest = None
    if data is not None and listed:
        eds = _editions(data.by_key[key])
        newest = eds[-1]["year"] if eds else None
    out = {"key": key, "year": year, "track": check_track(track), "path": path.as_posix(), "exists": path.exists(),
           "written": None, "age_days": None, "stale": False, "reason": "", "needs_writing": True,
           "newest_edition": newest, "in_ccfddl": listed, "max_age_days": BRIEF_MAX_AGE_DAYS}
    if not out["exists"]:
        out["reason"] = "no brief yet"
        return out
    written = None
    try:
        meta, _ = read_record(path)
        written = parse_day(meta.get("written"))
    except (BadRecord, OSError) as exc:
        out.update(stale=True, reason=f"the brief's front matter does not parse ({getattr(exc, 'message', exc)})")
        return out
    if written is None:
        written = datetime.fromtimestamp(path.stat().st_mtime).date()
    out["written"] = written.isoformat()
    out["age_days"] = max(0, (today - written).days)
    reasons = []
    if out["age_days"] > BRIEF_MAX_AGE_DAYS:
        reasons.append(f"older than {BRIEF_MAX_AGE_DAYS} days (written {written.isoformat()})")
    if newest is not None and newest > int(year):
        reasons.append(f"ccfddl lists a newer edition ({newest})")
    out["stale"] = bool(reasons)
    out["needs_writing"] = bool(reasons)
    out["reason"] = "; ".join(reasons) or "fresh"
    return out


# --------------------------------------------------------------------------- the watch list


class BadWatchList(BSError):
    code = "BAD_WATCH_LIST"


def read_watch(paths) -> dict:
    try:
        doc = read_json(paths.watch_list, default=None)
    except ValueError as exc:
        raise BadWatchList(f"{paths.watch_list.name} does not parse: {exc}",
                           f"Fix or remove {paths.watch_list.as_posix()}; its history is in watch-history.jsonl.")
    if doc is None:
        return {"schema": WATCH_SCHEMA, "venues": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("venues"), list):
        raise BadWatchList(f"{paths.watch_list.name} is not a watch list.",
                           f"Fix or remove {paths.watch_list.as_posix()}.")
    doc["venues"] = [v for v in doc["venues"] if isinstance(v, dict) and v.get("key") and v.get("year")]
    return doc


def write_watch(paths, doc: dict) -> None:
    doc["schema"] = WATCH_SCHEMA
    doc["venues"].sort(key=lambda v: (str(v.get("key")), int(v.get("year") or 0)))
    write_json_atomic(paths.watch_list, doc)


def _watched(doc: dict, key: str, year: int) -> dict | None:
    return next((v for v in doc["venues"] if v.get("key") == key and int(v.get("year") or 0) == int(year)), None)


def _history(paths, key, year, name, old, new, kind, source, at=None) -> dict:
    line = {"at": at or now_iso(), "key": key, "year": int(year), "name": name, "old": old, "new": new,
            "kind": kind, "source": source}
    append_jsonl(paths.watch_history, line)
    return line


def _next_date(entry: dict, today: date) -> dict | None:
    best = None
    for name, value in (entry.get("dates") or {}).items():
        d = parse_day(value)
        if d and d >= today and (best is None or d < best[1]):
            best = (name, d)
    return {"name": best[0], "date": best[1].isoformat(), "days_left": (best[1] - today).days} if best else None


def _entry_view(entry: dict, today: date) -> dict:
    confirmed = sorted(n for n, src in (entry.get("sources") or {}).items() if src and not is_ccfddl_source(src))
    return {**entry, "next": _next_date(entry, today), "confirmed_on_venue_page": confirmed}


def watch_list(paths, today: date) -> dict:
    doc = read_watch(paths)
    venues = [_entry_view(v, today) for v in doc["venues"]]
    venues.sort(key=lambda v: (v["next"]["date"] if v["next"] else "9999", v["key"]))
    return {"count": len(venues), "venues": venues, "path": paths.watch_list.as_posix()}


def _new_entry(data: VenueData, key: str, year: int) -> tuple[dict, dict | None]:
    s = data.by_key[key]
    conf = next((c for c in _editions(s) if c["year"] == int(year)), None)
    src = source_url(s)
    dates = edition_dates(conf) if conf else {}
    entry = {"key": key, "year": int(year), "title": clean(s.get("title"), NAME_MAX), "dates": dates,
             "timezone": clean((conf or {}).get("timezone"), 20) or "unknown",
             "link": clean((conf or {}).get("link"), 300), "sources": {n: src for n in dates}, "updated": now_iso()}
    return entry, conf


def watch_add(paths, data: VenueData, text: str, year: int, today: date) -> tuple[dict, list[str]]:
    year = check_year(year)
    key = data.resolve(text)
    doc = read_watch(paths)
    have = _watched(doc, key, year)
    if have:
        return {"added": False, "already_watched": True, "venue": _entry_view(have, today), "history": []}, []
    entry, conf = _new_entry(data, key, year)
    warnings = []
    if conf is None:
        warnings.append(f"ccfddl has no {year} edition of {entry['title']} yet. It is on the watch list; "
                        "`venue watch check` adds its dates when ccfddl lists them.")
    doc["venues"].append(entry)
    write_watch(paths, doc)
    at = entry["updated"]
    history = [_history(paths, key, year, n, None, d, "added", entry["sources"][n], at) for n, d in entry["dates"].items()]
    return {"added": True, "already_watched": False, "venue": _entry_view(entry, today), "history": history,
            "note": DATE_NOTE}, warnings


def _parse_pairs(pairs: list[str]) -> dict:
    out = {}
    for raw in pairs or []:
        name, sep, value = str(raw).partition("=")
        name = name.strip().lower().replace("-", "_")
        if not sep or name not in DATE_NAMES:
            raise UsageError(f"{clean(raw, 60)!r} is not NAME=YYYY-MM-DD.", "Names: " + ", ".join(DATE_NAMES) + ".")
        day = parse_day(value.strip())
        if day is None or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
            raise UsageError(f"{clean(value, 40)!r} is not a date.", "Write the date as YYYY-MM-DD.")
        out[name] = day.isoformat()
    return out


def watch_set(paths, data: VenueData | None, text: str, year: int, pairs: list[str], source: str, today: date, *,
              title: str = "", tz: str = "") -> tuple[dict, list[str]]:
    """Record dates read from the venue's own page. Adds the venue to the list when it is not on it."""
    year = check_year(year)
    dates = _parse_pairs(pairs)
    source = str(source or "").strip()
    if not _http_url(source):
        raise UsageError("--source must be the web page that states the date (an http or https link).",
                         "Pass the venue's dates page, such as https://iclr.cc/Conferences/2027/Dates.")
    key, listed = canonical_key(data, text)
    doc = read_watch(paths)
    entry = _watched(doc, key, year)
    warnings = []
    if entry is None:
        if listed:
            entry, _ = _new_entry(data, key, year)
            created = [(n, d, entry["sources"][n]) for n, d in entry["dates"].items()]
        else:
            entry = {"key": key, "year": int(year), "title": clean(title, NAME_MAX) or key.upper(), "dates": {},
                     "timezone": "unknown", "link": source, "sources": {}, "updated": now_iso()}
            created = []
            warnings.append(f"ccfddl does not list {key!r}: its dates come only from what you record here."
                            if data is not None else
                            f"ccfddl's data could not be loaded, so {key!r} was added as given, with only the "
                            "dates you recorded. Use ccfddl's key (`venue find`) to keep one entry per venue.")
        doc["venues"].append(entry)
        at = entry["updated"]
        for n, d, src in created:
            _history(paths, key, year, n, None, d, "added", src, at)
    if title.strip():
        entry["title"] = clean(title, NAME_MAX)
    if tz.strip():
        entry["timezone"] = clean(tz, 20)
    at = now_iso()
    history = []
    for name, new in dates.items():
        old = (entry.get("dates") or {}).get(name)
        entry.setdefault("dates", {})[name] = new
        entry.setdefault("sources", {})[name] = clean(source, 300)
        history.append(_history(paths, key, year, name, old, new, "set", clean(source, 300), at))
    entry["updated"] = at
    write_watch(paths, doc)
    return {"venue": _entry_view(entry, today), "history": history}, warnings


def watch_check(paths, data: VenueData | None, days: int, today: date) -> dict:
    """Compare ccfddl's current dates with the stored ones, record every change, list what is close.

    A later date is an extension, an earlier one moved earlier, a new one added; each
    is one history line with both dates and the source. A date recorded by hand from
    the venue's page is never overwritten: a disagreement is reported instead.
    """
    if days < 0:
        raise UsageError("--days cannot be negative.", "Give the number of days to look ahead, such as 30.")
    doc = read_watch(paths)
    changes, conflicts, hints, not_listed = [], [], [], []
    at = now_iso()
    if data is not None:
        for entry in doc["venues"]:
            key, year = entry["key"], int(entry["year"])
            s = data.by_key.get(key)
            conf = next((c for c in _editions(s) if c["year"] == year), None) if s else None
            if conf is None:
                not_listed.append(f"{key} {year}")
                continue
            src = source_url(s)
            fresh = edition_dates(conf)
            stored = entry.setdefault("dates", {})
            sources = entry.setdefault("sources", {})
            touched = False
            for name, new in fresh.items():
                old = stored.get(name)
                if old == new:
                    continue
                if old and not is_ccfddl_source(sources.get(name)):
                    conflicts.append({"key": key, "year": year, "name": name, "recorded": old,
                                      "recorded_source": sources.get(name), "ccfddl": new, "ccfddl_source": src})
                    continue
                kind = "added" if not old else ("extended" if new > old else "moved-earlier")
                stored[name], sources[name] = new, src
                changes.append(_history(paths, key, year, name, old, new, kind, src, at))
                touched = True
            for t in (conf.get("timeline") or [])[:1]:
                reb = parse_day(t.get("rebuttal_deadline")) if isinstance(t, dict) else None
                if reb and "rebuttal" not in stored:
                    hints.append({"key": key, "year": year, "name": "rebuttal", "ccfddl": reb.isoformat(),
                                  "source": src, "todo": "confirm on the venue's dates page, then `venue watch set`"})
            if not entry.get("link") and conf.get("link"):
                entry["link"] = clean(conf["link"], 300)
                touched = True
            if entry.get("timezone") in (None, "", "unknown") and conf.get("timezone"):
                entry["timezone"] = clean(conf["timezone"], 20)
                touched = True
            if touched:
                entry["updated"] = at
        if changes or any(e.get("updated") == at for e in doc["venues"]):
            write_watch(paths, doc)
    approaching = []
    for entry in doc["venues"]:
        for name, value in (entry.get("dates") or {}).items():
            d = parse_day(value)
            if d and 0 <= (d - today).days <= days:
                src = (entry.get("sources") or {}).get(name)
                approaching.append({"key": entry["key"], "year": int(entry["year"]), "title": entry.get("title"),
                                    "name": name, "date": d.isoformat(), "days_left": (d - today).days,
                                    "timezone": entry.get("timezone") or "unknown", "source": src,
                                    "confirmed_on_venue_page": bool(src) and not is_ccfddl_source(src)})
    approaching.sort(key=lambda a: (a["date"], a["key"], a["name"]))
    return {"today": today.isoformat(), "days": days, "watched": len(doc["venues"]), "changes": changes,
            "approaching": approaching, "conflicts": conflicts, "to_confirm": hints,
            "not_in_ccfddl": not_listed, "note": DATE_NOTE}


# --------------------------------------------------------------------------- accepted papers (dblp)


def dblp_client(transport):
    """Workstream A's dblp SPARQL client over `transport` (tests replace this)."""
    try:
        from .sources.dblp import DblpClient
    except ImportError:
        raise BSError("This version of brutal-scholar has no dblp client, so accepted papers cannot be listed.",
                      "Update the plugin and run /brutal-scholar:setup again.", code="DBLP_MISSING")
    return DblpClient(transport)


ACCEPTED_FETCH = 200             # records asked of dblp per edition (its most), before the track filter
# A record whose venue or link names one of these is not in the main-conference volume.
_SIDE_TRACK = re.compile(r"(?<![a-z])(?:findings|workshops?|demos?|demonstrations?|industry|student|srw|tutorials?)"
                         r"(?![a-z])", re.I)
_TOPIC_STOP = frozenset("a an and are as at be by for from in into is it its of on or the to via with we our this "
                        "that using based towards toward new".split())


def _paper(work) -> dict:
    from dataclasses import asdict
    ids = {k: clean(v, 200) for k, v in asdict(work.ids).items() if v and isinstance(v, str)}
    return {"title": clean(work.title, TITLE_MAX), "authors": [clean(a.name, NAME_MAX) for a in work.authors][:8],
            "year": work.year, "venue": clean(work.venue, NAME_MAX) or None, "ids": ids}


def side_track(work) -> str | None:
    """The side track a dblp record belongs to (findings, workshop, demo, industry, student, SRW), or None
    for the main conference. Read from its venue ("ACL (Findings)") and its links (".../2024.findings-acl.1")."""
    extra = getattr(work, "extra", None) or {}
    text = " ".join(str(x) for x in (getattr(work, "venue", None), extra.get("url")) if x)
    m = _SIDE_TRACK.search(text)
    return m.group(0).lower() if m else None


def _spread_key(work) -> str:
    """A stable order that is not alphabetical: the SHA-1 of the normalised title."""
    import hashlib
    from .resolve import norm_title
    return hashlib.sha1(norm_title(getattr(work, "title", "")).encode("utf-8")).hexdigest()


def _topic_words(text: str | None) -> list[str]:
    from .sources import query_words
    out: list[str] = []
    for w in query_words(text or "").lower().split():
        if len(w) > 1 and w not in _TOPIC_STOP and w not in out:
            out.append(w)
    return out


def topic_overlap(words: list[str], title: str | None) -> int:
    """How many of the topic's words the title has (a word also meets its longer form: "faithful",
    "faithfulness"; the shorter must have at least 5 letters)."""
    have = _topic_words(title)
    n = 0
    for w in words:
        if any(w == t or (min(len(w), len(t)) >= 5 and (t.startswith(w) or w.startswith(t))) for t in have):
            n += 1
    return n


def accepted(key: str, year: int, k: int, client, *, stream: str | None = None, all_tracks: bool = False,
             topic: str | None = None) -> tuple[dict, list, list]:
    """(the listing, the Work records, warnings) of one edition's accepted papers from dblp.

    `client` is anything with `by_venue_year(stream_key, year, limit) -> list[Work]`. dblp is asked for
    ACCEPTED_FETCH records (it sends only the stream and the year). Unless `all_tracks`, records from
    Findings, workshops, demos, industry and student tracks are dropped, keeping the main conference.
    The k returned are a deterministic spread (ordered by a hash of the title, not alphabetically), or,
    with `topic`, the papers whose titles share the most of its words first; the topic is used here only
    and never sent.
    """
    stream = stream or f"conf/{key}"
    warnings = []
    try:
        result = client.by_venue_year(stream, int(year), ACCEPTED_FETCH)
    except BSError:
        raise
    except Exception as exc:
        raise BSError(f"dblp could not be asked for {stream} {year} ({type(exc).__name__}).",
                      "Try again later; dblp's SPARQL service may be down.", code="DBLP_UNAVAILABLE")
    works = getattr(result, "works", result)          # a Lookup-like answer is accepted too
    status = getattr(result, "status", "ok")
    if status == "deferred":
        warnings.append(f"dblp did not answer ({getattr(result, 'reason', '') or 'deferred'}); try again later.")
    works = [w for w in (works or []) if getattr(w, "title", "")]
    fetched = len(works)
    dropped: dict[str, int] = {}
    if not all_tracks:
        kept = []
        for w in works:
            track = side_track(w)
            if track:
                dropped[track] = dropped.get(track, 0) + 1
            else:
                kept.append(w)
        works = kept
    words = _topic_words(topic)
    if words:
        works = sorted(works, key=lambda w: (-topic_overlap(words, w.title), _spread_key(w)))
    else:
        works = sorted(works, key=_spread_key)
    works = works[: int(k)]
    papers = [_paper(w) for w in works]
    if words:
        for p, w in zip(papers, works):
            p["topic_overlap"] = topic_overlap(words, w.title)
    out = {"key": key, "year": int(year), "stream": stream, "count": len(works), "papers": papers,
           "fetched": fetched, "main_track_only": not all_tracks, "other_tracks_dropped": dropped,
           "order": ("topic: most of the topic's words in the title first, then a stable spread" if words
                     else "a stable spread (by a hash of the title), not alphabetical"),
           "source": f"dblp SPARQL, stream {stream} (https://dblp.org/streams/{stream})", "licence": "CC0 (dblp)"}
    if words:
        out["topic_words"] = words
        out["on_topic"] = sum(1 for p in papers if p["topic_overlap"])
    if fetched >= ACCEPTED_FETCH:
        out["fetch_note"] = (f"dblp gave its first {ACCEPTED_FETCH} records for this edition (ordered by record "
                             "key, which follows the first author's name); the papers here are drawn from those.")
    if not works and status != "deferred":
        if fetched and not all_tracks:
            out["note"] = (f"All {fetched} records dblp gave are from side tracks ({', '.join(sorted(dropped))}); "
                           "run again with --all-tracks to see them.")
        else:
            out["note"] = (f"dblp lists no {year} papers for {stream} yet. dblp indexes proceedings months after a "
                           f"conference; try --year {int(year) - 1}.")
    return out, works, warnings


ABSTRACT_MAX = 2500     # as sources.Work.to_dict


def add_leads(paths, works: list, *, key: str, year: int, venue_label: str, stream: str) -> dict:
    """Each paper as a library lead with its venue set, offline. Papers the library has are skipped.

    dblp gives no abstracts, so a lead's abstract is normally empty (`entry show` says null); when the
    record came with one, the lead keeps it, cleaned, with its source in the provenance.
    """
    from .cli.add import _find
    from .identity import IdentityIndex, normalise_ids
    from .model import Entry
    from .store import Store

    store = Store(paths)
    ident = IdentityIndex(store)
    dblp_ids = {e.ids.dblp.lower(): e.id for e in store.iter_entries() if e.ids.dblp}
    added, already = [], []
    tag = f"venue:{key}-{int(year)}"
    day = now_date().isoformat()
    for w in works:
        ids = normalise_ids(w.ids)
        title = " ".join(str(w.title or "").split())
        known = dblp_ids.get((ids.dblp or "").lower()) if ids.dblp else None
        match, twin = (None, None) if known else _find(ident, store, ids, title)
        if known or match:
            already.append({"id": known or match.entry_id, "title": clean(title, TITLE_MAX)})
            continue
        abstract = clean(getattr(w, "abstract", None), ABSTRACT_MAX) or None     # dblp has none; keep another's
        entry = Entry(kind="lead", kind_confirmed=True, ids=ids, title=title, title_source="dblp",
                      authors=list(w.authors), venue=venue_label, year=w.year or int(year),
                      abstract=abstract, resolve_state="deferred")
        prov = entry.provenance
        prov.update({"added-from": f"venue accepted {key} {int(year)} (dblp {stream})", "title": "dblp",
                     "authors": "dblp", "venue": "venue accepted", "year": "dblp", "kind": "venue accepted"})
        if abstract:
            prov["abstract"] = clean(getattr(w, "source", "") or "dblp", 40)
        for k in ("doi", "arxiv", "acl", "openalex", "dblp"):
            if getattr(ids, k):
                prov[f"ids.{k}"] = "dblp"
        if twin:
            prov["possible_duplicate_of"] = twin
        entry.body = f"## {day}\n\n{tag} (accepted paper listed by dblp; added by `venue accepted --as-leads`)\n"
        entry = store.create(entry)
        ident.add(entry)
        if ids.dblp:
            dblp_ids[ids.dblp.lower()] = entry.id
        added.append(entry.summary())
    return {"added": added, "already_in_library": already, "tag": tag, "search_venue": venue_label}
