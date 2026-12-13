"""OpenAlex: a work by DOI or by OpenAlex ID, title and topic search, references and citing works.

WORKSTREAM C owns this file; workstream A added `topic_search`, `references` and `citing`;
workstream K1 added `referenced_works` (the reference lists of up to 50 works in one request).

No key and no email are sent, so requests draw on the small daily budget every
anonymous IP gets. ID and DOI lookups are free; a search costs $0.001 and a filter
query (references, citing works) $0.0001. Every paid call asks the transport what
is left first and answers `deferred` without a request when the day's budget is spent.
"""
from __future__ import annotations

import re
import urllib.parse

from ..http import OPENALEX_HOST
from ..model import Author, Ids, OpenAccess
from . import OPENALEX, Lookup, Work, answer, budget_left, query_words, squash

BASE = "https://api.openalex.org"
BATCH_MAX = 50                  # works per `openalex_id:W1|W2|...` filter query (referenced_works)
# Only the fields that are read: a full work record is many times larger.
SELECT = ("id,doi,title,publication_year,type,ids,authorships,primary_location,best_oa_location,locations,"
          "open_access,abstract_inverted_index,cited_by_count")

_WORK_ID = re.compile(r"(W\d+)$", re.I)
_ARXIV_URL = re.compile(r"arxiv\.org/(?:abs|pdf)/([a-z-]+(?:\.[a-z]{2})?/\d{7}|\d{4}\.\d{4,5})", re.I)
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(.+?)(?:v\d+)?$", re.I)
_DOI_URL = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.I)


def _tail(url: str | None, prefix: str) -> str | None:
    """"A5023888391" from "https://openalex.org/A5023888391"."""
    if not url:
        return None
    return url.rsplit("/", 1)[-1] if prefix in url else url


def abstract_from_index(index: dict | None) -> str | None:
    """OpenAlex stores an abstract as word -> positions. Put the words back in order."""
    if not isinstance(index, dict) or not index:
        return None
    placed: dict[int, str] = {}
    for word, positions in index.items():
        for p in positions or []:
            if isinstance(p, int):
                placed[p] = word
    return squash(" ".join(placed[p] for p in sorted(placed))) or None


def parse_work(w: dict) -> Work | None:
    if not isinstance(w, dict) or not w.get("id"):
        return None
    doi = _DOI_URL.sub("", w.get("doi") or "").lower() or None
    arxiv = None
    if doi and _ARXIV_DOI.match(doi):
        arxiv = _ARXIV_DOI.match(doi).group(1)
    primary = w.get("primary_location") or {}
    best = w.get("best_oa_location") or {}
    for loc in [primary, best, *(w.get("locations") or [])]:
        for key in ("landing_page_url", "pdf_url"):
            m = _ARXIV_URL.search((loc or {}).get(key) or "")
            if m and not arxiv:
                arxiv = m.group(1).lower()
    authors = []
    for a in w.get("authorships") or []:
        person = a.get("author") or {}
        name = squash(person.get("display_name") or a.get("raw_author_name"))
        if name:
            authors.append(Author(name=name, orcid=_tail(person.get("orcid"), "orcid.org"),
                                  openalex=_tail(person.get("id"), "openalex.org")))
    open_access = w.get("open_access") or {}
    oa = None
    if best or open_access:
        is_oa = open_access.get("is_oa")
        if is_oa is None and best:
            is_oa = bool(best.get("is_oa"))
        oa = OpenAccess(is_oa=is_oa, license=best.get("license"),
                        url=best.get("pdf_url") or best.get("landing_page_url") or open_access.get("oa_url"))
    m = _WORK_ID.search(w.get("id") or "")
    return Work(
        source=OPENALEX, title=squash(w.get("title") or w.get("display_name")), authors=authors,
        year=w.get("publication_year") if isinstance(w.get("publication_year"), int) else None,
        venue=squash((primary.get("source") or {}).get("display_name")) or None,
        abstract=abstract_from_index(w.get("abstract_inverted_index")),
        ids=Ids(doi=doi, arxiv=arxiv, openalex=m.group(1).upper() if m else None), oa=oa,
        extra={"cited_by_count": w.get("cited_by_count"), "type": w.get("type"),
               "pdf_url": best.get("pdf_url"), "license": best.get("license")})


class OpenAlexClient:
    def __init__(self, transport):
        self.transport = transport

    def by_doi(self, doi: str) -> Lookup:
        """Free. An arXiv DOI (10.48550/arXiv.<id>) works here too."""
        doi = _DOI_URL.sub("", (doi or "").strip()).lower()
        if not doi.startswith("10."):
            return Lookup("error", reason="not a DOI", source=OPENALEX)
        return self._one(f"{BASE}/works/doi:{urllib.parse.quote(doi, safe='/')}?select={SELECT}",
                         "openalex: work by DOI")

    def by_id(self, work_id: str) -> Lookup:
        """Free. `work_id` is an OpenAlex work ID such as W2963403868."""
        m = _WORK_ID.search((work_id or "").strip())
        if not m:
            return Lookup("error", reason="not an OpenAlex work ID", source=OPENALEX)
        return self._one(f"{BASE}/works/{m.group(1).upper()}?select={SELECT}", "openalex: work by ID")

    def _one(self, url: str, purpose: str) -> Lookup:
        response = self.transport.get(url, accept="application/json", purpose=purpose)
        bad = answer(response, OPENALEX)
        if bad is not None:
            return bad
        work = parse_work(response.json())
        if work is None:
            return Lookup("deferred", reason="unexpected answer", source=OPENALEX)
        return Lookup("ok", [work], source=OPENALEX, from_cache=response.from_cache)

    def searches_left(self) -> int | None:
        return budget_left(self.transport, OPENALEX_HOST)

    def search(self, title: str, per_page: int = 5) -> Lookup:
        """Works matching these words, best first. Costs budget: deferred when none is left."""
        words = query_words(title)
        if not words:
            return Lookup("error", reason="empty title", source=OPENALEX)
        left = self.searches_left()
        if left is not None and left <= 0:
            return Lookup("deferred", reason="budget spent for today", source=OPENALEX)
        url = f"{BASE}/works?search={urllib.parse.quote(words, safe='')}&per_page={int(per_page)}&select={SELECT}"
        response = self.transport.get(url, accept="application/json", purpose="openalex: title search")
        bad = answer(response, OPENALEX)
        if bad is not None:
            return bad
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return Lookup("deferred", reason="unexpected answer", source=OPENALEX)
        works = [w for w in (parse_work(r) for r in data["results"]) if w is not None]
        return Lookup("ok" if works else "not_found", works, source=OPENALEX, from_cache=response.from_cache)

    # -- topic search and the citation graph (workstream A) ---------------------
    def topic_search(self, query: str, per_page: int = 10, years: tuple[int, int] | None = None) -> Lookup:
        """Works about these words, OpenAlex's relevance order. Costs one search: deferred when none is left."""
        words = query_words(query)
        if not words:
            return Lookup("error", reason="empty query", source=OPENALEX)
        left = self.searches_left()
        if left is not None and left <= 0:
            return Lookup("deferred", reason="budget spent for today", source=OPENALEX)
        span = f"&filter=publication_year:{int(years[0])}-{int(years[1])}" if years else ""
        return self._list(f"{BASE}/works?search={urllib.parse.quote(words, safe='')}{span}"
                          f"&per_page={_page(per_page)}&select={SELECT}", "openalex: topic search")

    def references(self, work_id: str, per_page: int = 25) -> Lookup:
        """The works this one cites (its `referenced_works`), most cited first. One filter query."""
        return self._graph("cited_by", work_id, per_page, "openalex: references")

    def citing(self, work_id: str, per_page: int = 25) -> Lookup:
        """The works that cite this one, most cited first. One filter query."""
        return self._graph("cites", work_id, per_page, "openalex: citing works")

    def _graph(self, name: str, work_id: str, per_page: int, purpose: str) -> Lookup:
        m = _WORK_ID.search((work_id or "").strip())
        if not m:
            return Lookup("error", reason="not an OpenAlex work ID", source=OPENALEX)
        left = self.searches_left()
        if left is not None and left <= 0:
            return Lookup("deferred", reason="budget spent for today", source=OPENALEX)
        return self._list(f"{BASE}/works?filter={name}:{m.group(1).upper()}&sort=cited_by_count:desc"
                          f"&per_page={_page(per_page)}&select={SELECT}", purpose)

    # -- the reference lists of several works at once (workstream K1) -----------
    def referenced_works(self, work_ids) -> Lookup:
        """Each work's own `referenced_works`, for up to BATCH_MAX works in one filter query.

        Each Work carries only its OpenAlex ID and `extra["referenced_works"]` (OpenAlex IDs).
        Costs one filter query: deferred without a request when the day's budget is spent.
        """
        ids = list(dict.fromkeys(m.group(1).upper() for m in (_WORK_ID.search(str(w or "").strip()) for w in work_ids)
                                 if m))
        if not ids or len(ids) > BATCH_MAX:
            return Lookup("error", reason=f"give 1 to {BATCH_MAX} OpenAlex work IDs", source=OPENALEX)
        left = self.searches_left()
        if left is not None and left <= 0:
            return Lookup("deferred", reason="budget spent for today", source=OPENALEX)
        url = f"{BASE}/works?filter=openalex_id:{'|'.join(ids)}&select=id,referenced_works&per_page={BATCH_MAX}"
        response = self.transport.get(url, accept="application/json", purpose="openalex: reference lists")
        bad = answer(response, OPENALEX)
        if bad is not None:
            return bad
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return Lookup("deferred", reason="unexpected answer", source=OPENALEX)
        works = []
        for r in data["results"]:
            m = _WORK_ID.search(str((r or {}).get("id") or "")) if isinstance(r, dict) else None
            if not m:
                continue
            cited = [c.group(1).upper() for c in (_WORK_ID.search(str(x)) for x in (r.get("referenced_works") or [])
                                                  if isinstance(x, str)) if c]
            works.append(Work(source=OPENALEX, ids=Ids(openalex=m.group(1).upper()),
                              extra={"referenced_works": cited}))
        return Lookup("ok" if works else "not_found", works, source=OPENALEX, from_cache=response.from_cache)

    def _list(self, url: str, purpose: str) -> Lookup:
        response = self.transport.get(url, accept="application/json", purpose=purpose)
        bad = answer(response, OPENALEX)
        if bad is not None:
            return bad
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return Lookup("deferred", reason="unexpected answer", source=OPENALEX)
        works = [w for w in (parse_work(r) for r in data["results"]) if w is not None]
        total = (data.get("meta") or {}).get("count")
        lookup = Lookup("ok" if works else "not_found", works, source=OPENALEX, from_cache=response.from_cache)
        lookup.total = total if isinstance(total, int) else None     # how many OpenAlex has in all
        return lookup


def _page(per_page: int) -> int:
    """OpenAlex serves 1 to 200 records a page."""
    return max(1, min(200, int(per_page)))
