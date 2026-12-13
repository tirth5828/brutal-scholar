"""The citation neighbourhood of an entry. WORKSTREAM K1 owns this file.

    refs(paths, config, ref, refresh=False)    the works the entry cites, kept in its refs.json
    cited_by(paths, config, ref, k=25)         the works that cite it ("who cites my paper")
    among(paths, config, ref)                  which of its references cite each other

    library/<slug>/refs.json   {schema, entry, work, looked_up_by, fetched, total, complete,
                                refs: [{ids, title, year, first_author, in_library}]}

`in_library` is the slug of the library entry that holds the work, or null. It is worked out again
from the library each time refs.json is read, so a paper added later is marked.

Every request goes through the sources layer (`discover.citations`, `OpenAlexClient.referenced_works`)
over the transport `discover.transport_for` builds, so it is paced, cached, logged and counted against
the OpenAlex budget. A draft is never looked up (`http.may_lookup`), and the offline switch sends
nothing. When OpenAlex cannot answer now (budget spent, rate limit, network down) the answer lists
what was `deferred` and the command still exits 0; a stored refs.json is kept as it was.

`among` asks OpenAlex for the reference lists of up to 50 references per request
(`filter=openalex_id:W1|W2|...`), so 120 references cost 3 filter queries, and stops asking
as soon as the budget is spent or the source refuses.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .errors import BSError
from .fsutil import read_json, write_json_atomic
from .model import Ids, now_iso, shown_path
from .safety import NAME_MAX, TITLE_MAX, clean

REFS_FILE = "refs.json"
REFS_MAX = 200                  # one OpenAlex page: the most references one request returns
CITED_WITHIN_SHOWN = 15
SCHEMA = 1
OFFLINE = "offline: sources are switched off in the config, so nothing was sent"


class NoIdentifier(BSError):
    code = "NO_IDENTIFIER"


class NotPublic(BSError):
    code = "NOT_PUBLIC"


# --------------------------------------------------------------------------- the entry and its identifier


def _entry(paths, ref: str):
    from .store import Store
    return Store(paths).get(ref)


def lookup_id(entry) -> str:
    """The identifier the entry's work is looked up by: OpenAlex ID, then DOI, then arXiv ID."""
    ids = entry.ids
    for value in (ids.openalex, ids.doi, ids.arxiv, *(ids.alt_dois or [])):
        if value:
            return value
    if ids.acl:
        return f"10.18653/v1/{ids.acl}"
    raise NoIdentifier(f"{entry.slug} has no DOI, arXiv ID or OpenAlex ID, so its citations cannot be looked up.",
                       f"Run `brutal-scholar resolve {entry.id} --json` to look its identifiers up. If it still has "
                       "none, the work has no public record to follow; add the published version with "
                       "`brutal-scholar add <DOI or arXiv ID> --json`.")


def _check(entry, config, *, need_id: bool = True) -> str | None:
    """The identifier to send, or None when sources are switched off. Raises for a draft or no identifier."""
    from .http import may_lookup
    if entry.kind == "draft":
        raise NotPublic(f"{entry.slug} is a draft: unpublished work is never looked up online.",
                        "Once it is published, set its kind with `brutal-scholar entry set "
                        f"{entry.id} kind own-paper --json` and give it its DOI or arXiv ID.")
    given = lookup_id(entry) if need_id else ""
    if config.offline:
        return None
    if not may_lookup(entry, config):
        raise NotPublic(f"{entry.slug} may not be looked up online.",
                        f"Confirm its kind with `brutal-scholar entry set {entry.id} kind <kind> --json` first.")
    return given


def _transport(paths, config, entry):
    from . import discover
    return discover.Tagged(discover.transport_for(paths, config), f"graph {entry.id}")


def _offline() -> list[dict]:
    return [{"source": "openalex", "reason": OFFLINE}]


# --------------------------------------------------------------------------- the library marks


def _marker(paths) -> Callable[[Ids, str, str | None], str | None]:
    """ids, title, first author -> the slug of the library entry that holds the work, or None."""
    from .discover import library_finder
    from .store import Store
    find = library_finder(paths)
    slugs = {e.id: e.slug for e in Store(paths).iter_entries()}

    def mark(ids: Ids, title: str, first_author: str | None) -> str | None:
        try:
            found = find(ids, title or "", first_author)
        except Exception:
            return None
        return slugs.get(found) if found else None
    return mark


def _row(record: dict) -> dict:
    """One work as it is stored and shown: ids, title, year, first author, in_library."""
    authors = record.get("authors") or []
    return {"ids": dict(record.get("ids") or {}), "title": record.get("title") or "", "year": record.get("year"),
            "first_author": authors[0] if authors else None, "in_library": record.get("in_library")}


def _ids_of(raw) -> Ids:
    raw = raw if isinstance(raw, dict) else {}

    def one(key):
        v = raw.get(key)
        return clean(v, 200) or None if isinstance(v, str) else None
    alts = [clean(a, 200) for a in raw.get("alt_dois") or [] if isinstance(a, str)]
    return Ids(doi=one("doi"), alt_dois=[a for a in alts if a], arxiv=one("arxiv"), acl=one("acl"),
               openalex=one("openalex"), dblp=one("dblp"))


def _stored_row(raw, mark) -> dict | None:
    """A row read back from refs.json (a file anyone could edit): cleaned, and marked from the library now."""
    if not isinstance(raw, dict):
        return None
    ids = _ids_of(raw.get("ids"))
    shown_ids = {k: v for k, v in (("doi", ids.doi), ("arxiv", ids.arxiv), ("acl", ids.acl),
                                   ("openalex", ids.openalex), ("dblp", ids.dblp)) if v}
    if ids.alt_dois:
        shown_ids["alt_dois"] = ids.alt_dois
    title = clean(raw.get("title") if isinstance(raw.get("title"), str) else "", TITLE_MAX)
    author = clean(raw.get("first_author"), NAME_MAX) if isinstance(raw.get("first_author"), str) else ""
    year = raw.get("year") if isinstance(raw.get("year"), int) and not isinstance(raw.get("year"), bool) else None
    return {"ids": shown_ids, "title": title, "year": year, "first_author": author or None,
            "in_library": mark(ids, title, author or None)}


# --------------------------------------------------------------------------- refs.json


def refs_path(paths, entry) -> Path:
    return paths.library / entry.slug / REFS_FILE


def _load(path: Path) -> dict | None:
    try:
        doc = read_json(path, default=None)
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("refs"), list):
        return None
    return doc


def _head(entry) -> dict:
    return {"entry": entry.id, "slug": entry.slug, "title": clean(entry.title, TITLE_MAX)}


def _from_file(entry, path: Path, doc: dict, mark) -> dict:
    rows = [r for r in (_stored_row(raw, mark) for raw in doc["refs"]) if r is not None]
    total = doc.get("total") if isinstance(doc.get("total"), int) else None
    work = clean(doc.get("work"), 40) if isinstance(doc.get("work"), str) else None
    return {**_head(entry), "found": True, "from_file": True, "file": shown_path(path.as_posix()), "work": work or None,
            "fetched": clean(doc.get("fetched"), 40) if isinstance(doc.get("fetched"), str) else None,
            "total": total, "complete": total is None or len(rows) >= total, "count": len(rows),
            "in_library": sum(1 for r in rows if r["in_library"]), "refs": rows, "deferred": []}


def _empty(entry, deferred: list, found=None) -> dict:
    return {**_head(entry), "found": found, "from_file": False, "file": None, "work": None, "fetched": None,
            "total": None, "complete": False, "count": 0, "in_library": 0, "refs": [], "deferred": deferred}


def refs(paths, config, ref: str, *, refresh: bool = False, transport=None, entry=None) -> dict:
    """The works this entry cites: from refs.json, or looked up (and stored) when there is none or asked to."""
    from . import discover
    entry = entry or _entry(paths, ref)
    path = refs_path(paths, entry)
    stored = None if refresh else _load(path)
    if stored is not None:                           # read from the file: nothing is sent
        return _from_file(entry, path, stored, _marker(paths))
    given = _check(entry, config)
    mark = _marker(paths)
    if given is None:
        return _kept(entry, path, mark, _offline())
    transport = transport or _transport(paths, config, entry)
    data = discover.citations("refs", given, transport=transport, k=REFS_MAX, library=mark)
    if data["deferred"]:
        return _kept(entry, path, mark, data["deferred"], found=data["found"] or None)
    if not data["found"]:
        return _empty(entry, [], found=False)
    rows = [_row(r) for r in data["results"]]
    total = data["total"] if isinstance(data["total"], int) else len(rows)
    work = (data["work"] or {}).get("ids", {}).get("openalex")
    doc = {"schema": SCHEMA, "entry": entry.id, "work": work, "looked_up_by": clean(given, 120), "fetched": now_iso(),
           "total": total, "complete": len(rows) >= total, "refs": rows}
    write_json_atomic(path, doc)
    return {**_head(entry), "found": True, "from_file": False, "file": shown_path(path.as_posix()), "work": work,
            "fetched": doc["fetched"], "total": total, "complete": doc["complete"], "count": len(rows),
            "in_library": sum(1 for r in rows if r["in_library"]), "refs": rows, "deferred": []}


def _kept(entry, path: Path, mark, deferred: list, found=None) -> dict:
    """Nothing could be looked up now: what refs.json already holds (or nothing), with what was deferred."""
    stored = _load(path)
    if stored is None:
        return _empty(entry, deferred, found)
    return {**_from_file(entry, path, stored, mark), "deferred": deferred}


# --------------------------------------------------------------------------- who cites it


def cited_by(paths, config, ref: str, *, k: int = 25, transport=None, warn=None) -> dict:
    """The works that cite this entry, most cited first, each marked when it is in the library."""
    from . import discover
    entry = _entry(paths, ref)
    given = _check(entry, config)
    k = discover.clamp_k(k, warn, 1, REFS_MAX)
    base = {**_head(entry), "found": None, "work": None, "total": None, "count": 0, "in_library": 0, "results": []}
    if given is None:
        return {**base, "deferred": _offline()}
    transport = transport or _transport(paths, config, entry)
    data = discover.citations("cites", given, transport=transport, k=k, library=_marker(paths))
    rows = [_row(r) for r in data["results"]]
    return {**base, "found": data["found"], "work": (data["work"] or {}).get("ids", {}).get("openalex"),
            "total": data["total"], "count": len(rows), "in_library": sum(1 for r in rows if r["in_library"]),
            "results": rows, "deferred": data["deferred"]}


# --------------------------------------------------------------------------- which references cite each other


def _brief(row: dict) -> dict:
    return {"title": row["title"], "year": row["year"], "openalex": row["ids"].get("openalex"),
            "in_library": row["in_library"]}


def among(paths, config, ref: str, *, transport=None) -> dict:
    """Which of this entry's references cite each other, from their own reference lists, 50 per request."""
    from .sources import OPENALEX, Lookup
    from .sources.openalex import BATCH_MAX, OpenAlexClient
    entry = _entry(paths, ref)
    _check(entry, config, need_id=not refs_path(paths, entry).is_file())
    if not config.offline:
        transport = transport or _transport(paths, config, entry)
    known = refs(paths, config, ref, transport=transport, entry=entry)
    rows = known["refs"]
    deferred = list(known["deferred"])
    by_id: dict[str, dict] = {}
    for row in rows:
        wid = row["ids"].get("openalex")
        if wid and wid not in by_id:
            by_id[wid] = row
    wids = list(by_id)
    base = {**_head(entry), "refs": len(rows), "with_openalex_id": len(wids),
            "unchecked": [r["title"] for r in rows if not r["ids"].get("openalex")]}
    batches = [wids[i:i + BATCH_MAX] for i in range(0, len(wids), BATCH_MAX)]
    lists: dict[str, list[str]] = {}
    requests = 0
    if batches and config.offline:
        deferred.append({"source": OPENALEX, "step": "reference lists", "reason": OFFLINE, "works": wids})
        batches = []
    client = OpenAlexClient(transport) if batches else None
    for i, batch in enumerate(batches):
        left = client.searches_left()
        if left is not None and left <= 0:           # asked before each request: the budget may run out mid-way
            lookup = Lookup("deferred", reason="budget spent for today", source=OPENALEX)
        else:
            requests += 1
            try:
                lookup = client.referenced_works(batch)
            except Exception as exc:                 # a body no parser expected: a deferral, never a traceback
                lookup = Lookup("deferred", reason=f"unexpected answer ({type(exc).__name__})", source=OPENALEX)
        if lookup.status in ("deferred", "error"):
            rest = [w for b in batches[i:] for w in b]
            deferred.append({"source": OPENALEX, "step": "reference lists", "reason": clean(lookup.reason, 200),
                             "works": rest})
            break
        for work in lookup.works:
            if work.ids.openalex in by_id:
                lists[work.ids.openalex] = list(work.extra.get("referenced_works") or [])
    pairs = []
    counts: dict[str, int] = {}
    for citing in wids:
        for cited in dict.fromkeys(lists.get(citing, [])):
            if cited in by_id and cited != citing:
                pairs.append({"citing": _brief(by_id[citing]), "cited": _brief(by_id[cited])})
                counts[cited] = counts.get(cited, 0) + 1
    order = {w: i for i, w in enumerate(wids)}
    within = sorted(counts, key=lambda w: (-counts[w], order[w]))[:CITED_WITHIN_SHOWN]
    return {**base, "checked": len(lists), "requests": requests, "pairs": pairs,
            "cited_within": [{**_brief(by_id[w]), "cited_by_refs": counts[w]} for w in within],
            "deferred": deferred}
