"""Crossref: a work by DOI, and a bibliographic query. WORKSTREAM C owns this file.

No key and no `mailto` are sent, so requests use Crossref's public pool. arXiv
DOIs (10.48550/...) are DataCite DOIs: Crossref does not have them, so the
client answers `not_found` for one without asking.
"""
from __future__ import annotations

import html
import re
import urllib.parse

from ..model import Author, Ids, OpenAccess
from . import CROSSREF, Lookup, Work, answer, squash

BASE = "https://api.crossref.org"
SELECT = "DOI,title,author,container-title,issued,type,abstract,license"

_DOI_URL = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.I)
_TAG = re.compile(r"<[^>]+>")
_CC = re.compile(r"creativecommons\.org/(?:licenses|publicdomain)/([a-z-]+)(?:/(\d\.\d))?", re.I)


def _text(value) -> str:
    """Crossref text can carry JATS or HTML tags and entities."""
    return squash(html.unescape(_TAG.sub(" ", value or "")))


def _first(value) -> str:
    return _text(value[0]) if isinstance(value, list) and value else _text(value if isinstance(value, str) else "")


def parse_item(it: dict) -> Work | None:
    if not isinstance(it, dict) or not it.get("DOI"):
        return None
    authors = []
    for a in it.get("author") or []:
        name = squash(" ".join(x for x in (a.get("given"), a.get("family")) if x)) or squash(a.get("name"))
        if name:
            orcid = (a.get("ORCID") or "").rsplit("/", 1)[-1] or None
            authors.append(Author(name=name, orcid=orcid))
    year = None
    for key in ("issued", "published", "published-print", "published-online"):
        parts = ((it.get(key) or {}).get("date-parts") or [[None]])[0]
        if parts and isinstance(parts[0], int):
            year = parts[0]
            break
    oa = None
    for lic in it.get("license") or []:
        m = _CC.search(lic.get("URL") or "")
        if m:
            name = "cc0" if m.group(1).lower() == "zero" else "cc-" + m.group(1).lower()
            oa = OpenAccess(is_oa=True, license=name, url=None)
            break
    abstract = _text(it.get("abstract"))
    abstract = re.sub(r"^abstract\s*[:.]?\s+", "", abstract, flags=re.I) if abstract else ""
    return Work(source=CROSSREF, title=_first(it.get("title")), authors=authors, year=year,
                venue=_first(it.get("container-title")) or None, abstract=abstract or None,
                ids=Ids(doi=str(it["DOI"]).lower()), oa=oa, extra={"type": it.get("type")})


class CrossrefClient:
    def __init__(self, transport):
        self.transport = transport

    def by_doi(self, doi: str) -> Lookup:
        doi = _DOI_URL.sub("", (doi or "").strip()).lower()
        if not doi.startswith("10."):
            return Lookup("error", reason="not a DOI", source=CROSSREF)
        if doi.startswith("10.48550/"):
            return Lookup("not_found", reason="arXiv DOIs are not registered with Crossref", source=CROSSREF)
        response = self.transport.get(f"{BASE}/works/{urllib.parse.quote(doi, safe='')}",
                                      accept="application/json", purpose="crossref: work by DOI")
        bad = answer(response, CROSSREF)
        if bad is not None:
            return bad
        data = response.json()
        work = parse_item((data or {}).get("message") if isinstance(data, dict) else None)
        if work is None:
            return Lookup("deferred", reason="unexpected answer", source=CROSSREF)
        return Lookup("ok", [work], source=CROSSREF, from_cache=response.from_cache)

    def search(self, text: str, rows: int = 5) -> Lookup:
        """A free-form reference or title, best matches first. The caller checks the match."""
        text = squash(text)[:300]
        if not text:
            return Lookup("error", reason="empty query", source=CROSSREF)
        url = (f"{BASE}/works?query.bibliographic={urllib.parse.quote(text, safe='')}"
               f"&rows={int(rows)}&select={SELECT}")
        response = self.transport.get(url, accept="application/json", purpose="crossref: bibliographic query")
        bad = answer(response, CROSSREF)
        if bad is not None:
            return bad
        data = response.json()
        items = ((data or {}).get("message") or {}).get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return Lookup("deferred", reason="unexpected answer", source=CROSSREF)
        works = [w for w in (parse_item(i) for i in items) if w is not None]
        return Lookup("ok" if works else "not_found", works, source=CROSSREF, from_cache=response.from_cache)
