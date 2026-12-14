"""Discovery: search the online sources, follow citations, fetch open-access papers. WORKSTREAM A owns this file.

The command `brutal-scholar sources ...` is a thin shell over these functions:

    search(query, transport=..., sources=..., k=..., years=..., embargo=..., library=...)
    citations("refs" | "cites", id, transport=..., k=..., library=...)
    get_work(id, transport=..., library=...)
    fetch(id, paths=..., transport=..., library=...)
    budget(transport)

Privacy (spec, Global Constraints):

* only a short query leaves the machine: `check_query` refuses one over QUERY_MAX
  characters, so a pasted draft paragraph or an idea's text never becomes a request;
* `embargo=True` sends nothing at all: the plan of what would have been searched is
  built over a transport that only writes down the URLs;
* every request goes through the caller's transport (`http.HttpTransport` in the
  command), which is anonymous, paced, cached and logged. `Tagged` puts the caller's
  purpose tag (a review or idea ID) on each outbound log line.

A source that cannot answer now (OpenAlex budget spent, a 429, a bot check, the
network down, a host resting after a refusal) is listed under `deferred`, never
raised: the caller gets what the other sources had, and the run exits 0.

Every string that leaves here for an agent went through `safety.clean`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from .errors import BSError, NotFound, UsageError
from .http import HOST_INTERVAL, DEFAULT_INTERVAL, OPENALEX_HOST, UNLIMITED, HttpResponse, classify, prefer_https
from .identity import normalise_arxiv, normalise_doi, normalise_ids, normalise_openalex, title_key
from .model import Ids
from .safety import NAME_MAX, TITLE_MAX, clean
from .sources import ARXIV, CROSSREF, OPENALEX, Lookup, Work, answer, query_words, squash
from .sources.arxiv import ArxivClient
from .sources.core import CORE, CoreClient
from .sources.crossref import BASE as CROSSREF_BASE, SELECT as CROSSREF_SELECT, CrossrefClient, parse_item
from .sources.dblp import DBLP, DblpClient
from .sources.openalex import OpenAlexClient

QUERY_MAX = 300
SENT_MAX = 1000          # a source's own query expression, as `searched` shows it (arXiv's adds field names)
DEFAULT_SOURCES = (OPENALEX, ARXIV, CROSSREF, CORE)
ALL_SOURCES = DEFAULT_SOURCES + (DBLP,)          # dblp only on request: it asks for 10 s between requests
HOSTS = {OPENALEX: OPENALEX_HOST, ARXIV: "export.arxiv.org", CROSSREF: "api.crossref.org",
         CORE: "api.core.ac.uk", DBLP: "sparql.dblp.org"}
K_MIN, K_MAX = 1, 50
ABSTRACT_MAX = 2000
AUTHORS_SHOWN = 10
YEAR_MIN, YEAR_MAX = 1900, 2100
PDF_ACCEPT = "application/pdf"

# Which source is believed first, per field (see resolve.py for the same reasoning). The order the
# records arrive in never matters: every field is picked by source.
_TITLE_ORDER = (ARXIV, OPENALEX, CROSSREF, DBLP, CORE)
_AUTHOR_ORDER = (OPENALEX, ARXIV, CROSSREF, DBLP, CORE)
# Venue and year come together, from one record (`_venue_year`): the published version's
# DOI-registered record first (OpenAlex, Crossref, then dblp), else the arXiv preprint's own.
_PUBLISHED_ORDER = (OPENALEX, CROSSREF, DBLP)
_VENUE_ORDER = (OPENALEX, CROSSREF, DBLP, CORE, ARXIV)
_ABSTRACT_ORDER = (ARXIV, OPENALEX, CORE, CROSSREF)
_PDF_ORDER = (ARXIV, OPENALEX, CORE)

QUERY_FIX = ("Shorten it to a few keywords: the problem, the method or the setting, in 3 to 8 words. "
             "Never paste a draft passage or an idea's text as a query; it would leave the machine.")


class NotOpenAccess(BSError):
    """The work is closed: nothing to fetch."""
    code = "NOT_OPEN_ACCESS"


class NoPdfLink(BSError):
    """The work is open access, but no source gives a direct link to its PDF."""
    code = "NO_PDF_LINK"


# --------------------------------------------------------------------------- input


def check_query(text: str | None) -> str:
    """The query with its whitespace collapsed. A usage error when it is empty or too long to send."""
    query = " ".join((text or "").split())
    if not query:
        raise UsageError("The query is empty.", 'Give a few keywords, such as `brutal-scholar sources search '
                                                '"graph neural network oversmoothing" --json`.')
    if len(query) > QUERY_MAX:
        raise UsageError(f"The query is {len(query)} characters long; at most {QUERY_MAX} may leave the machine.",
                         QUERY_FIX)
    return query


def parse_years(text: str | None) -> tuple[int, int] | None:
    """(first, last) from "2021" or "2019-2023"; None when no year was given."""
    if text is None or not str(text).strip():
        return None
    m = re.fullmatch(r"\s*(\d{4})\s*(?:[-:]\s*(\d{4})\s*)?", str(text))
    if not m:
        raise UsageError(f"{clean(text, 40)!r} is not a year or a range of years.", "Use --year 2021 or --year 2019-2023.")
    first, last = int(m.group(1)), int(m.group(2) or m.group(1))
    if first > last:
        first, last = last, first
    if first < YEAR_MIN or last > YEAR_MAX:
        raise UsageError(f"{first}-{last} is outside {YEAR_MIN}-{YEAR_MAX}.", "Use --year 2021 or --year 2019-2023.")
    return first, last


def clamp_k(k: int, warn: Callable[[str], None] | None = None, low: int = K_MIN, high: int = K_MAX) -> int:
    if low <= k <= high:
        return k
    kept = max(low, min(high, k))
    if warn:
        warn(f"-k must be between {low} and {high}; using {kept}.")
    return kept


_OPENALEX_ID = re.compile(r"^(?:https?://(?:api\.)?openalex\.org/(?:works/)?)?(W\d+)/?$", re.I)


def parse_id(text: str | None) -> Ids:
    """The identifier in a DOI, an arXiv ID or an OpenAlex work ID (bare or as a link)."""
    given = (text or "").strip().strip("<>\"'").strip()
    m = _OPENALEX_ID.match(given)
    if m:
        return Ids(openalex=normalise_openalex(m.group(1)))
    arxiv = normalise_arxiv(given)
    if arxiv:
        return Ids(arxiv=arxiv)
    doi = normalise_doi(given)
    if doi:
        return normalise_ids(Ids(doi=doi))           # an arXiv DOI becomes the arXiv ID
    raise UsageError(f"{clean(given, 120)!r} is not a DOI, an arXiv ID or an OpenAlex work ID.",
                     "Give one such as 10.18653/v1/N19-1423, 1706.03762 or W2963403868. "
                     "To find a paper by its title, use `brutal-scholar sources search`.")


# --------------------------------------------------------------------------- transports


def transport_for(paths, config):
    """The real transport (tests replace this function)."""
    from .http import HttpTransport
    return HttpTransport(paths, config=config)


class Tagged:
    """A transport that puts the caller's purpose tag on every outbound log line."""

    def __init__(self, inner, tag: str = ""):
        self.inner = inner
        self.tag = clean(tag, 60)

    def get(self, url: str, *, accept: str = "application/json", purpose: str = "") -> HttpResponse:
        if self.tag:
            purpose = f"{self.tag} | {purpose}" if purpose else self.tag
        return self.inner.get(url, accept=accept, purpose=purpose)

    def budget_left(self, host: str) -> int:
        fn = getattr(self.inner, "budget_left", None)
        return fn(host) if callable(fn) else UNLIMITED

    def cooloff(self, host: str) -> tuple[float, str]:
        fn = getattr(self.inner, "cooloff", None)
        return fn(host) if callable(fn) else (0.0, "")


class _Planner:
    """Writes down what would be asked and sends nothing (the embargo)."""

    def __init__(self):
        self.urls: list[str] = []

    def get(self, url: str, *, accept: str = "application/json", purpose: str = "") -> HttpResponse:
        self.urls.append(url)
        return HttpResponse(url=url, accept=accept, error="refused: embargo, nothing is sent")

    def budget_left(self, host: str) -> int:
        return UNLIMITED

    def cooloff(self, host: str) -> tuple[float, str]:
        return 0.0, ""


class Clients:
    """Every source client over one transport."""

    def __init__(self, transport):
        self.transport = transport
        self.openalex = OpenAlexClient(transport)
        self.arxiv = ArxivClient(transport)
        self.crossref = CrossrefClient(transport)
        self.core = CoreClient(transport)
        self.dblp = DblpClient(transport)


def crossref_topic(transport, query: str, rows: int = 10, years: tuple[int, int] | None = None) -> Lookup:
    """Crossref works about these words: articles, proceedings papers and preprints only.

    Crossref's plain `query` (the resolver's `query.bibliographic` is for references).
    The type filter keeps out the reviews, components and datasets Crossref also registers.
    """
    words = query_words(query)
    if not words:
        return Lookup("error", reason="empty query", source=CROSSREF)
    flt = "type:journal-article,type:proceedings-article,type:posted-content"
    if years:
        flt += f",from-pub-date:{int(years[0])},until-pub-date:{int(years[1])}"
    url = (f"{CROSSREF_BASE}/works?query={urllib.parse.quote(words, safe='')}"
           f"&filter={urllib.parse.quote(flt, safe=':,-')}&rows={max(1, min(100, int(rows)))}&select={CROSSREF_SELECT}")
    response = transport.get(url, accept="application/json", purpose="crossref: topic search")
    bad = answer(response, CROSSREF)
    if bad is not None:
        return bad
    data = response.json()
    items = ((data or {}).get("message") or {}).get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return Lookup("deferred", reason="unexpected answer", source=CROSSREF)
    works = [w for w in (parse_item(i) for i in items) if w is not None]
    return Lookup("ok" if works else "not_found", works, source=CROSSREF, from_cache=response.from_cache)


def _topic(name: str, clients: Clients, query: str, k: int, years) -> Lookup:
    if name == OPENALEX:
        return clients.openalex.topic_search(query, k, years)
    if name == ARXIV:
        return clients.arxiv.search(query, k, years)
    if name == CROSSREF:
        return crossref_topic(clients.transport, query, k, years)
    if name == CORE:
        return clients.core.search(query, k, years)
    if name == DBLP:
        return clients.dblp.title_lookup(query, k, years)
    return Lookup("error", reason="unknown source", source=name)


def _guarded(name: str, call: Callable[[], Lookup]) -> Lookup:
    """A source's answer; an unexpected failure inside a client is a deferral, never a traceback."""
    try:
        return call()
    except Exception as exc:                     # a body no parser expected: report it, keep the other sources
        return Lookup("deferred", reason=f"unexpected answer ({type(exc).__name__})", source=name)


# --------------------------------------------------------------------------- merging


@dataclass
class _Group:
    works: list[tuple[int, Work]] = field(default_factory=list)       # (rank within its source, work)
    order: int = 0

    @property
    def best(self) -> int:
        return min(r for r, _ in self.works)


def _published(work: Work) -> bool:
    doi = work.ids.doi or ""
    return bool(doi) and not doi.startswith("10.48550/")


def _preprint_venue(venue: str | None) -> bool:
    v = (venue or "").strip().lower()
    return "arxiv" in v or v == "corr"


def _venue_year(works: Sequence[Work]) -> tuple[str | None, int | None]:
    """(venue, year) of a work from its records, by a fixed precedence:

    1. The published version: the first record, in _PUBLISHED_ORDER, that carries a publisher DOI or
       names a venue other than arXiv. Its venue and its year (the DOI-registered metadata). When it
       has no year, the next such record's.
    2. Otherwise the preprint: venue "arXiv", and the year of arXiv's own record (its first version).
       arXiv's free-text journal reference is the authors' note, never the venue.
    3. Otherwise the first record, in _VENUE_ORDER, that names a venue, and the first that has a year.
    """
    published = [w for s in _PUBLISHED_ORDER for w in works
                 if w.source == s and (_published(w) or (w.venue and not _preprint_venue(w.venue)))]
    if published:
        first = published[0]
        venue = first.venue
        year = next((w.year for w in published if w.year), None)
        if venue and _preprint_venue(venue):
            venue = "arXiv"
        return venue, year or next((w.year for w in _in_order(works, _VENUE_ORDER) if w.year), None)
    preprints = [w for w in works if w.source == ARXIV or _preprint_venue(w.venue)]
    if preprints:
        own = next((w.year for w in works if w.source == ARXIV and w.year), None)
        return "arXiv", own or next((w.year for w in _in_order(works, _VENUE_ORDER) if w.year), None)
    ordered = _in_order(works, _VENUE_ORDER)
    return (next((w.venue for w in ordered if w.venue), None), next((w.year for w in ordered if w.year), None))


def _in_order(works: Sequence[Work], order: Sequence[str]) -> list[Work]:
    """The records sorted by the source order (stable within a source), others last."""
    return sorted(works, key=lambda w: _rank(order, w.source))


def _keys(work: Work) -> list[str]:
    ids = normalise_ids(work.ids)
    keys = [f"doi:{d}" for d in [ids.doi, *ids.alt_dois] if d]
    if ids.arxiv:
        keys.append(f"arxiv:{ids.arxiv}")
    if ids.openalex:
        keys.append(f"openalex:{ids.openalex}")
    if ids.dblp:
        keys.append(f"dblp:{ids.dblp}")
    tk = title_key(work.title)
    if len(tk) >= 12 and len(tk.split()) >= 3:      # a short title alone is too weak to merge on
        keys.append(f"title:{tk}")
    return keys


def _years_agree(a: Work, b: Work) -> bool:
    return a.year is None or b.year is None or abs(a.year - b.year) <= 2


def group_works(lookups: Sequence[Lookup]) -> list[list[Work]]:
    """Works from several sources grouped into one list per work: by DOI, then arXiv ID, then normalised title.

    Identifier keys always join. A title key joins only when the years are within two of
    each other (a preprint and its publication), so two works that share a title stay apart.
    Groups come back best first: the best rank any source gave, then how many sources found it.
    """
    groups: list[_Group] = []
    index: dict[str, int] = {}
    seen = 0
    for lookup in lookups:
        for rank, work in enumerate(lookup.works):
            hits = []
            for key in _keys(work):
                g = index.get(key)
                if g is None or g in hits:
                    continue
                if key.startswith("title:") and not all(_years_agree(work, w) for _, w in groups[g].works):
                    continue
                hits.append(g)
            if not hits:
                groups.append(_Group(order=seen))
                seen += 1
                target = len(groups) - 1
            else:
                target = min(hits)
                for g in sorted(set(hits) - {target}, reverse=True):     # fold the other groups into the first
                    groups[target].works.extend(groups[g].works)
                    groups[g].works = []
            groups[target].works.append((rank, work))
            for _, w in groups[target].works:
                for key in _keys(w):
                    index[key] = target
    live = [g for g in groups if g.works]
    live.sort(key=lambda g: (g.best, -len({w.source for _, w in g.works}), g.order))
    return [[w for _, w in sorted(g.works, key=lambda p: p[0])] for g in live]


def _pick(works: Sequence[Work], order: Sequence[str], has) -> Work | None:
    for source in order:
        for w in works:
            if w.source == source and has(w):
                return w
    return next((w for w in works if has(w)), None)


def _merged_ids(works: Sequence[Work]) -> Ids:
    out = Ids()
    for w in sorted(works, key=lambda w: not _published(w)):     # a publisher DOI first
        ids = normalise_ids(w.ids)
        for key in ("doi", "arxiv", "acl", "openalex", "dblp"):
            value = getattr(ids, key)
            if not value:
                continue
            if not getattr(out, key):
                setattr(out, key, value)
            elif key == "doi" and value != out.doi and value not in out.alt_dois:
                out.alt_dois.append(value)
        for d in ids.alt_dois:
            if d != out.doi and d not in out.alt_dois:
                out.alt_dois.append(d)
    return normalise_ids(out)


def _pdf_url(w: Work) -> str | None:
    if w.source == OPENALEX:
        return w.extra.get("pdf_url") or None
    if w.source == CORE:
        return w.extra.get("pdf_url") or None
    if w.source == ARXIV and w.oa is not None:
        return w.oa.url
    return None


def _landing(ids: Ids, works: Sequence[Work]) -> str | None:
    if ids.doi:
        return f"https://doi.org/{ids.doi}"
    if ids.arxiv:
        return f"https://arxiv.org/abs/{ids.arxiv}"
    for w in works:
        for key in ("url", "landing_url", "dblp_url"):
            if w.extra.get(key):
                return str(w.extra[key])
    if ids.openalex:
        return f"https://openalex.org/{ids.openalex}"
    return None


def combine(works: Sequence[Work], library: Callable | None = None) -> dict:
    """One record from several sources' records of the same work. Every string is cleaned."""
    title_w = _pick(works, _TITLE_ORDER, lambda w: w.title)
    author_w = _pick(works, _AUTHOR_ORDER, lambda w: w.authors)
    abstract_w = _pick(works, _ABSTRACT_ORDER, lambda w: w.abstract)
    ids = _merged_ids(works)
    title = clean(title_w.title if title_w else "", TITLE_MAX)
    authors = [clean(a.name, NAME_MAX) for a in (author_w.authors if author_w else [])]
    venue, year = _venue_year(works)
    pdf = next((u for u in (_pdf_url(w) for w in sorted(works, key=lambda w: _rank(_PDF_ORDER, w.source))) if u), None)
    says = [w.oa.is_oa for w in works if w.oa is not None and w.oa.is_oa is not None]
    is_oa = True if (any(says) or (ids.arxiv and any(w.source == ARXIV for w in works))) else (False if says else None)
    licence = next((w.extra.get("license") for w in works if w.source == OPENALEX and w.extra.get("license")), None) \
        or next((w.oa.license for w in works if w.oa is not None and w.oa.license), None)
    oa_url = pdf or next((w.oa.url for w in works if w.oa is not None and w.oa.is_oa and w.oa.url), None)
    cited = next((w.extra.get("cited_by_count") for w in works
                  if w.source == OPENALEX and isinstance(w.extra.get("cited_by_count"), int)), None)
    record = {
        "source": works[0].source if works else "",
        "sources": sorted({w.source for w in works}, key=lambda s: _rank(ALL_SOURCES, s)),
        "title": title,
        "authors": authors[:AUTHORS_SHOWN],
        "n_authors": len(authors),
        "year": year,
        "venue": clean(venue, 200) or None,
        "ids": {k: v for k, v in (("doi", ids.doi), ("arxiv", ids.arxiv), ("acl", ids.acl),
                                  ("openalex", ids.openalex), ("dblp", ids.dblp)) if v},
        "abstract": clean(abstract_w.abstract, ABSTRACT_MAX) if abstract_w else None,
        "oa": is_oa,
        "oa_url": clean(oa_url, 500) or None,
        "pdf_url": clean(pdf, 500) or None,
        "licence": clean(licence, 60) or None,
        "url": clean(_landing(ids, works), 500) or None,
        "cited_by": cited,
        "in_library": None,
    }
    if ids.alt_dois:
        record["ids"]["alt_dois"] = list(ids.alt_dois)
    if library is not None:
        try:
            record["in_library"] = library(ids, title_w.title if title_w else "",
                                           author_w.authors[0].name if author_w and author_w.authors else None)
        except Exception:
            record["in_library"] = None
    return record


def _rank(order: Sequence[str], source: str) -> int:
    return order.index(source) if source in order else len(order)


def merge(lookups: Sequence[Lookup], library: Callable | None = None) -> list[dict]:
    """The merged, cleaned records of several sources' answers, best first, each with its rank."""
    out = []
    for n, works in enumerate(group_works(lookups), 1):
        record = combine(works, library)
        record["rank"] = n
        out.append(record)
    return out


# --------------------------------------------------------------------------- the library


def library_finder(paths) -> Callable[[Ids, str, str | None], str | None]:
    """A function that answers the library's entry ID for a work, or None.

    The same identity index `add` and `resolve` use: identifiers first, then a careful
    title match, which counts only when it is close enough to call it the same paper.
    An empty or missing library answers None for everything.
    """
    from .identity import IdentityIndex
    from .store import Store
    try:
        index = IdentityIndex(Store(paths))
    except Exception:
        return lambda ids, title, first_author: None

    def find(ids: Ids, title: str, first_author: str | None) -> str | None:
        match = index.find(ids, title=title or None, first_author=first_author)
        if match is None or (match.by == "fuzzy" and (match.score or 0.0) < 0.95):
            return None
        return match.entry_id
    return find


# --------------------------------------------------------------------------- search


def _searched(name: str, lookup: Lookup, step: str = "") -> dict:
    """One line of `searched`. A source that rewrites the query (arXiv) also gives the query it sent:
    `query` is the one whose answer this is, and `step` says when that was a fallback, after which query."""
    item = {"source": name, "status": lookup.status, "count": len(lookup.works)}
    sent = getattr(lookup, "sent", None) or []
    if not step and len(sent) > 1:
        step = f"fallback after no hits for: {clean(sent[0], SENT_MAX)}"
    if step:
        item["step"] = step
    if lookup.status != "ok" and lookup.reason:
        item["reason"] = clean(lookup.reason, 200)
    if sent:
        item["query"] = clean(sent[-1], SENT_MAX)
    return item


def search(query: str, *, transport=None, sources: Sequence[str] | None = None, k: int = 10,
           years: tuple[int, int] | None = None, embargo: bool = False, library: Callable | None = None) -> dict:
    """Search the sources for a short query and merge what came back.

    With `embargo`, nothing is sent: the answer is the plan of the requests that would have been made.
    """
    query = check_query(query)
    names = [n for n in dict.fromkeys(sources or DEFAULT_SOURCES)]
    unknown = [n for n in names if n not in ALL_SOURCES]
    if unknown:
        raise UsageError(f"Unknown source {clean(unknown[0], 40)!r}.", f"Use one of: {', '.join(ALL_SOURCES)}.")
    k = max(K_MIN, min(K_MAX, int(k)))
    base = {"query": query, "sources": names, "k": k, "years": list(years) if years else None, "embargo": embargo}
    if embargo:
        planner = _Planner()
        clients = Clients(planner)
        plan = []
        for name in names:
            start = len(planner.urls)
            _guarded(name, lambda: _topic(name, clients, query, k, years))
            plan.extend({"source": name, "host": HOSTS[name], "url": url} for url in planner.urls[start:])
        return {**base, "results": [], "searched": [], "deferred": [], "plan": plan, "requests_sent": 0,
                "note": "Embargo: nothing was sent. The plan lists the requests a search would have made."}
    if transport is None:
        raise ValueError("search needs a transport unless it is embargoed")
    clients = Clients(transport)
    answered, searched, deferred = [], [], []
    for name in names:
        lookup = _guarded(name, lambda: _topic(name, clients, query, k, years))
        searched.append(_searched(name, lookup))
        if lookup.status == "deferred":
            deferred.append({"source": name, "reason": clean(lookup.reason, 200)})
        if lookup.works:
            answered.append(lookup)
    return {**base, "results": merge(answered, library), "searched": searched, "deferred": deferred}


# --------------------------------------------------------------------------- one work, and its citations


def _openalex_work(clients: Clients, ids: Ids) -> Lookup:
    """The work's OpenAlex record by its OpenAlex ID, DOI or arXiv DOI. All three are free."""
    if ids.openalex:
        return clients.openalex.by_id(ids.openalex)
    if ids.doi:
        return clients.openalex.by_doi(ids.doi)
    if ids.arxiv:
        return clients.openalex.by_doi(f"10.48550/arxiv.{ids.arxiv}")
    return Lookup("error", reason="no identifier", source=OPENALEX)


def _note(lookup: Lookup, name: str, step: str, searched: list, deferred: list) -> None:
    searched.append(_searched(name, lookup, step))
    if lookup.status == "deferred":
        deferred.append({"source": name, "step": step, "reason": clean(lookup.reason, 200)})


def _work_records(given: str, clients: Clients) -> tuple[Ids, list[Work], list, list]:
    """(the parsed ID, every source's record of the work, searched, deferred).

    OpenAlex first (free by ID or DOI): it knows the published version of a preprint. Then arXiv for
    an arXiv ID. When OpenAlex has no record (it rests, or does not know the work), Crossref is asked
    for the publisher DOI given, or named in arXiv's own record, so the venue and year are the
    published version's whichever source answered (`_venue_year`).
    """
    ids = parse_id(given)
    searched: list = []
    deferred: list = []
    works: list[Work] = []
    oa = _guarded(OPENALEX, lambda: _openalex_work(clients, ids))
    _note(oa, OPENALEX, "the work", searched, deferred)
    if oa.ok:
        works.append(oa.work)
    arxiv_id = ids.arxiv or (oa.work.ids.arxiv if oa.ok else None)
    ax = None
    if arxiv_id:
        ax = _guarded(ARXIV, lambda: clients.arxiv.by_id(arxiv_id))
        _note(ax, ARXIV, "the work", searched, deferred)
        if ax.ok:
            works.append(ax.work)
    doi = ids.doi or (oa.work.ids.doi if oa.ok else None) or (ax.work.ids.doi if ax is not None and ax.ok else None)
    if doi and not oa.ok and not doi.startswith("10.48550/"):
        cr = _guarded(CROSSREF, lambda: clients.crossref.by_doi(doi))
        _note(cr, CROSSREF, "the work", searched, deferred)
        if cr.ok:
            works.append(cr.work)
    return ids, works, searched, deferred


def keep_given_doi(record: dict, given: str) -> dict:
    """Put the DOI the work was looked up by back into the record's `ids`.

    `normalise_ids` moves an arXiv DOI (10.48550/arXiv.<id>) to the arXiv key, which is right
    for matching but left a preprint looked up by its DOI with no DOI at all. The DOI asked
    for fills `doi` when the work has none, and is otherwise listed in `alt_dois`.
    """
    given = (given or "").strip().strip("<>\"'").strip()
    if _OPENALEX_ID.match(given) or normalise_arxiv(given):
        return record
    doi = normalise_doi(given)
    if not doi:
        return record
    ids = record["ids"]
    alts = list(ids.get("alt_dois") or [])
    if doi == ids.get("doi") or doi in alts:
        return record
    if not ids.get("doi"):
        record["ids"] = {"doi": doi, **{k: v for k, v in ids.items() if k != "doi"}}
    else:
        ids["alt_dois"] = alts + [doi]
    return record


def get_work(given: str, *, transport, library: Callable | None = None) -> dict:
    """One work by DOI, arXiv ID or OpenAlex ID: metadata, abstract and open-access link."""
    clients = Clients(transport)
    ids, works, searched, deferred = _work_records(given, clients)
    record = keep_given_doi(combine(works, library), given) if works else None
    return {"id": clean(given, 120), "found": record is not None, "work": record,
            "searched": searched, "deferred": deferred}


def citations(kind: str, given: str, *, transport, k: int = 25, library: Callable | None = None) -> dict:
    """`refs`: the works this one cites. `cites`: the works that cite it. Most cited first, from OpenAlex."""
    if kind not in ("refs", "cites"):
        raise ValueError(kind)
    clients = Clients(transport)
    ids = parse_id(given)
    searched: list = []
    deferred: list = []
    k = max(1, min(200, int(k)))
    work = _guarded(OPENALEX, lambda: _openalex_work(clients, ids))
    _note(work, OPENALEX, "the work", searched, deferred)
    base = {"id": clean(given, 120), "direction": kind, "k": k}
    if not work.ok or not work.work.ids.openalex:
        return {**base, "found": False, "work": None, "results": [], "total": None,
                "searched": searched, "deferred": deferred}
    w = work.work
    step = "references" if kind == "refs" else "citing works"
    call = clients.openalex.references if kind == "refs" else clients.openalex.citing
    lookup = _guarded(OPENALEX, lambda: call(w.ids.openalex, k))
    _note(lookup, OPENALEX, step, searched, deferred)
    total = getattr(lookup, "total", None)
    return {**base, "found": True, "work": combine([w], library),
            "results": merge([lookup], library) if lookup.works else [],
            "total": total if isinstance(total, int) else None,
            "searched": searched, "deferred": deferred}


# --------------------------------------------------------------------------- fetch


_KEY_SHAPE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,47}$")
PAPER_EXTS = ("pdf", "json", "md")


def paper_key(ids: Ids, salt: str = "") -> str:
    """A short, Windows-safe file name for a fetched paper: arxiv-1706-03762, doi-10-1038-nature14539, ...

    Never the identifier itself: a DOI holds "/" and may hold "..", a backslash or anything
    else a source sends. The key is the identifier's `records.slug` (lower-case letters,
    digits and dashes) behind a fixed prefix, checked against [a-z0-9.-] once more.
    """
    from .records import slug
    for prefix, value in (("arxiv", ids.arxiv), ("doi", ids.doi), ("openalex", ids.openalex)):
        if value:
            if salt:
                key = f"{prefix}-{slug(value, 33)}-{hashlib.sha1(salt.encode('utf-8')).hexdigest()[:6]}"
            else:
                key = f"{prefix}-{slug(value, 40)}"
            if not _KEY_SHAPE.match(key):            # cannot happen with slug(); checked so it never can
                key = f"{prefix}-{hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]}"
            return key
    raise UsageError("The work has no identifier to name its file by.", "Give a DOI, an arXiv ID or an OpenAlex ID.")


def paper_file(paths, key: str, ext: str) -> Path:
    """papers/<key>.<ext>, refused unless the key has the safe shape and the path stays inside papers/."""
    if ext not in PAPER_EXTS or not _KEY_SHAPE.match(key or ""):
        raise BSError(f"Refused an unsafe file name for a fetched paper: {clean(key, 60)!r}.",
                      "Report this: the paper key should be made of a-z, 0-9, dots and dashes only.", code="UNSAFE_PATH")
    root = Path(paths.papers).resolve()
    path = (root / f"{key}.{ext}").resolve()
    if path.parent != root:
        raise BSError(f"Refused a path outside papers/: {clean(str(path), 120)!r}.",
                      "Report this: a fetched paper is only ever written into the data folder's papers/.",
                      code="UNSAFE_PATH")
    return path


def _id_text(ids: Ids) -> str:
    return next((f"{k}:{v}" for k, v in (("arxiv", ids.arxiv), ("doi", ids.doi), ("openalex", ids.openalex)) if v), "")


def _slot(paths, ids: Ids) -> tuple[str, dict | None]:
    """(the key to use for this work, what an earlier fetch of it wrote, or None)."""
    want = _id_text(ids)
    key = paper_key(ids)
    meta_file = paper_file(paths, key, "json")
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None
        if isinstance(meta, dict) and meta.get("work_id") == want:
            return key, meta if (paper_file(paths, key, "pdf")).exists() else None
        if isinstance(meta, dict):                    # another work slugs to the same name
            key = paper_key(ids, salt=want)
            meta_file = paper_file(paths, key, "json")
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    meta = None
                if isinstance(meta, dict) and meta.get("work_id") == want and (paper_file(paths, key, "pdf")).exists():
                    return key, meta
    return key, None


def _shown(paths, key: str, meta: dict, already: bool) -> dict:
    from .model import shown_path
    text = paper_file(paths, key, "md")
    return {"fetched": True, "already": already, "key": key,
            "pdf": shown_path(paper_file(paths, key, "pdf")),
            "text": shown_path(text) if text.exists() else None,
            "meta": shown_path(paper_file(paths, key, "json")),
            "licence": meta.get("licence"), "pages": meta.get("pages"),
            "title": clean(meta.get("title"), TITLE_MAX), "source_url": clean(meta.get("source_url"), 500),
            "fetched_at": meta.get("fetched_at"), "deferred": []}


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(part, path)
    except BaseException:
        try:
            os.unlink(part)
        except OSError:
            pass
        raise


def page_text(pdf_path: Path) -> tuple[str, int]:
    """(page-anchored markdown, pages) of a PDF, through the scanner's one PDF reader."""
    from .model import Candidate
    from .scan import probe_pdf
    from .text import pages_to_markdown
    st = pdf_path.stat()
    probe = probe_pdf(pdf_path, Candidate(path=str(pdf_path), name=pdf_path.name, size=st.st_size,
                                          mtime_ns=st.st_mtime_ns, name_verdict="paper"))
    pages = list(probe.pages or [])
    return (pages_to_markdown(pages) if any(p.strip() for p in pages) else ""), (probe.n_pages or len(pages))


def fetch(given: str, *, paths, transport, now: Callable[[], str] | None = None) -> dict:
    """Download an open-access PDF into papers/ as <key>.pdf, with <key>.json and page-anchored <key>.md.

    A closed work is refused with NOT_OPEN_ACCESS, and an open-access work no source links a PDF for with
    NO_PDF_LINK (its landing page in the fix); both exit 1. A paper fetched before is
    returned as it is, with no request. A source or host that cannot answer now gives
    `fetched: false` with the reason and a `deferred` list, never an error.
    """
    from .fsutil import write_json_atomic, write_text_atomic
    ids = parse_id(given)
    key, meta = _slot(paths, ids)
    if meta is not None:
        return _shown(paths, key, meta, already=True)

    clients = Clients(transport)
    ids, works, searched, deferred = _work_records(given, clients)
    if not works:
        if deferred:
            return {"fetched": False, "already": False, "key": None, "reason": "no source could answer for now",
                    "searched": searched, "deferred": deferred}
        raise NotFound(f"No source knows {clean(given, 120)!r}.",
                       "Check the DOI or arXiv ID. To find a paper by its words, use `brutal-scholar sources search`.")
    record = combine(works)
    merged = _merged_ids(works)
    canonical = Ids(arxiv=merged.arxiv, doi=merged.doi, openalex=merged.openalex)
    key, meta = _slot(paths, canonical)
    if meta is not None:
        return _shown(paths, key, meta, already=True)

    if merged.arxiv:
        ax = next((w for w in works if w.source == ARXIV and w.oa and w.oa.url), None)
        pdf_url, via = (ax.oa.url if ax else f"https://arxiv.org/pdf/{merged.arxiv}"), ARXIV
    elif record["oa"] and record["pdf_url"]:
        pdf_url, via = record["pdf_url"], next((w.source for w in works if _pdf_url(w)), OPENALEX)
    elif record["oa"]:
        landing = record["oa_url"] or record["url"]
        raise NoPdfLink(
            f"{clean(record['title'], 120)!r} is open access, but no source gives a direct PDF link.",
            (f"Open the landing page: {landing}" if landing else "Find the paper's landing page in a browser")
            + ". Save the PDF from there into one of your paper folders and run `brutal-scholar ingest`. Until then, "
            "use its abstract (`brutal-scholar sources get <id>`) and mark it abstract only.")
    else:
        raise NotOpenAccess(
            f"{clean(record['title'], 120)!r} is not open access, so it is not fetched.",
            "Read it through your library's access, save the PDF into one of your paper folders and run "
            "`brutal-scholar ingest`. Until then, use its abstract (`brutal-scholar sources get <id>`) and mark it "
            "abstract only.")

    # The link came from a source's record: untrusted. The transport checks that it reaches only a
    # public address (http.check_public_url) and refuses it otherwise, sending nothing.
    pdf_url = prefer_https(pdf_url)
    response = transport.get(pdf_url, accept=PDF_ACCEPT, purpose=f"{via}: open-access PDF")
    outcome, reason = classify(response, PDF_ACCEPT)
    if outcome != "ok":
        why = {"rate_limited": "rate limited", "blocked": "blocked by a bot check", "network_error": "network down",
               "cooling_off": "the host is resting after a refusal", "offline": "offline",
               "refused": f"the link was not sent ({response.error.removeprefix('refused: ')})"}.get(
            outcome, f"HTTP {response.status}" if response.status else outcome)
        item = {"source": via, "step": "the PDF", "reason": clean(why, 200)}
        retry = outcome in ("rate_limited", "network_error", "cooling_off", "offline", "server_error", "blocked")
        return {"fetched": False, "already": False, "key": key, "reason": item["reason"],
                "oa_url": record["oa_url"], "searched": searched, "deferred": (deferred + [item]) if retry else deferred}
    if not response.body.startswith(b"%PDF"):
        return {"fetched": False, "already": False, "key": key, "oa_url": record["oa_url"],
                "reason": "the open-access link did not give a PDF (it may be a landing page); download it by hand",
                "searched": searched, "deferred": deferred}

    pdf_path = paper_file(paths, key, "pdf")
    _write_bytes_atomic(pdf_path, response.body)
    markdown, pages = page_text(pdf_path)
    text_name = None
    if markdown:
        write_text_atomic(paper_file(paths, key, "md"), markdown)
        text_name = f"{key}.md"
    licence = record["licence"]
    meta = {"key": key, "work_id": _id_text(canonical), "given": clean(given, 120), "ids": record["ids"],
            "title": record["title"], "year": record["year"], "venue": record["venue"],
            "licence": licence,
            "licence_note": None if licence else ("arXiv's API does not state the licence; see the abstract page"
                                                  if via == ARXIV else "no source states the licence"),
            "source": via, "source_url": pdf_url, "landing_url": record["url"],
            "fetched_at": (now or _now)(), "pages": pages, "bytes": len(response.body),
            "sha1": hashlib.sha1(response.body).hexdigest(), "text": text_name, "text_parser": "pypdf"}
    write_json_atomic(paper_file(paths, key, "json"), meta)
    out = _shown(paths, key, meta, already=False)
    out["searched"], out["deferred"] = searched, deferred
    if not markdown:
        out["warning"] = "the PDF has no text layer that could be read; only the PDF and its record were written"
    return out


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# --------------------------------------------------------------------------- budget


def budget(transport) -> dict:
    """What each source allows now: OpenAlex's searches left today, pacing, and any host resting after a refusal."""
    rows = []
    for name in ALL_SOURCES:
        host = HOSTS[name]
        left_s, why = transport.cooloff(host) if callable(getattr(transport, "cooloff", None)) else (0.0, "")
        fn = getattr(transport, "budget_left", None)
        searches = fn(host) if callable(fn) and name == OPENALEX else None
        rows.append({"source": name, "host": host, "seconds_between_requests": HOST_INTERVAL.get(host, DEFAULT_INTERVAL),
                     "daily_searches_left": searches if searches is None or searches < UNLIMITED else None,
                     "resting_seconds": int(left_s) if left_s > 0 else 0, "resting_because": why or None,
                     "default": name in DEFAULT_SOURCES})
    report = transport.budget_report() if callable(getattr(transport, "budget_report", None)) else None
    return {"sources": rows, "openalex": report}
