"""CORE: open-access repository copies, searched by words. WORKSTREAM A owns this file.

CORE's API v3 answers with no key and no registration, "subject to our rate limits".
The transport keeps it to one request per 3 s (`http.HOST_INTERVAL`), the pace that
drew no refusal when it was measured (ticket #17). CORE is slow (about 1.7 s) and
puts each hit's whole full text in the answer. That text is never kept here: its
licence was under review in 2025, and a search needs only the metadata and abstract.
A hit with a `downloadUrl` is a repository copy anyone may read; that link is the
open-access link.
"""
from __future__ import annotations

import urllib.parse

from ..identity import normalise_ids
from ..model import Author, Ids, OpenAccess
from . import Lookup, Work, answer, query_words, squash

CORE = "core"
BASE = "https://api.core.ac.uk/v3"
MAX_LIMIT = 50


def _year(value) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 1000 <= value <= 2100:
        return value
    text = str(value or "")[:4]
    return int(text) if text.isdigit() and 1000 <= int(text) <= 2100 else None


def _identifier(hit: dict, kind: str) -> str | None:
    for ident in hit.get("identifiers") or []:
        if isinstance(ident, dict) and str(ident.get("type") or "").upper() == kind:
            value = str(ident.get("identifier") or "").strip()
            if value:
                return value
    return None


def _arxiv_from_oai(hit: dict) -> str | None:
    """CORE often names an arXiv copy only by its OAI identifier, "oai:arxiv.org:2312.08976"."""
    for ident in hit.get("identifiers") or []:
        value = str(ident.get("identifier") or "") if isinstance(ident, dict) else ""
        if value.lower().startswith("oai:arxiv.org:"):
            return value.split(":", 2)[2]
    for value in hit.get("oaiIds") or []:
        if str(value).lower().startswith("oai:arxiv.org:"):
            return str(value).split(":", 2)[2]
    return None


def parse_hit(hit: dict) -> Work | None:
    """One search hit as a Work. The full text is dropped."""
    if not isinstance(hit, dict) or not squash(hit.get("title")):
        return None
    authors = []
    for a in hit.get("authors") or []:
        name = squash(a.get("name") if isinstance(a, dict) else a)
        if name:
            authors.append(Author(name=name))
    journals = [j for j in hit.get("journals") or [] if isinstance(j, dict) and squash(j.get("title"))]
    venue = squash(journals[0]["title"]) if journals else None
    ids = normalise_ids(Ids(doi=hit.get("doi") or _identifier(hit, "DOI"),
                            arxiv=hit.get("arxivId") or _identifier(hit, "ARXIV_ID") or _arxiv_from_oai(hit)))
    download = squash(hit.get("downloadUrl")) or None
    oa = OpenAccess(is_oa=True, license=None, url=download) if download else None
    return Work(source=CORE, title=squash(hit.get("title")), authors=authors,
                year=_year(hit.get("yearPublished")) or _year(hit.get("publishedDate")),
                venue=venue or squash(hit.get("publisher")) or None,
                abstract=squash(hit.get("abstract")) or None, ids=ids, oa=oa,
                extra={"core_id": hit.get("id"), "pdf_url": download,
                       "landing_url": f"https://core.ac.uk/works/{hit['id']}" if hit.get("id") else None})


def search_url(words: str, limit: int, years: tuple[int, int] | None = None) -> str:
    query = words
    if years:
        query = f"({words}) AND yearPublished>={int(years[0])} AND yearPublished<={int(years[1])}"
    return f"{BASE}/search/works?q={urllib.parse.quote(query, safe='')}&limit={int(limit)}"


class CoreClient:
    def __init__(self, transport):
        self.transport = transport

    def search(self, text: str, limit: int = 10, years: tuple[int, int] | None = None) -> Lookup:
        """Works matching these words, CORE's best first."""
        words = query_words(text)
        if not words:
            return Lookup("error", reason="empty query", source=CORE)
        limit = max(1, min(MAX_LIMIT, int(limit)))
        response = self.transport.get(search_url(words, limit, years), accept="application/json",
                                      purpose="core: search")
        bad = answer(response, CORE)
        if bad is not None:
            return bad
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return Lookup("deferred", reason="unexpected answer", source=CORE)
        works = [w for w in (parse_hit(h) for h in data["results"]) if w is not None]
        return Lookup("ok" if works else "not_found", works, source=CORE, from_cache=response.from_cache)
