"""arXiv: lookup by ID, title search and topic search over the public API.

WORKSTREAM C owns this file; workstream A added `search` (topic search).

GET only, host export.arxiv.org, no key (arXiv has none). The transport keeps the
documented pace of one request per 3 s and caches an identical query for a day.
Several IDs go in one request (`by_ids`), which is the polite way to resolve a batch.
"""
from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET

from ..model import Author, Ids, OpenAccess
from . import ARXIV, Lookup, Work, answer, query_words, squash

API = "https://export.arxiv.org/api/query"
ACCEPT = "application/atom+xml"
BATCH = 20

_NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom",
       "os": "http://a9.com/-/spec/opensearch/1.1/"}
_NEW_ID = re.compile(r"^\d{4}\.\d{4,5}$")
_OLD_ID = re.compile(r"^[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7}$", re.I)
_ABS = re.compile(r"arxiv\.org/abs/(.+?)(v\d+)?$", re.I)


def split_id(arxiv_id: str) -> tuple[str, str | None] | None:
    """("1706.03762", "v7") from "arXiv:1706.03762v7"; None when it is not an arXiv ID."""
    raw = re.sub(r"^arxiv:", "", (arxiv_id or "").strip(), flags=re.I)
    m = re.match(r"^(.*?)(v\d+)?$", raw)
    base, version = m.group(1), m.group(2)
    if _NEW_ID.match(base):
        return base, version
    if _OLD_ID.match(base):
        return base.lower(), version
    return None


def _plain_xml(body: bytes) -> bool:
    """Is this UTF-8 XML with no DTD?

    The standard library parser is used (defusedxml is not a dependency), so the
    two XML attacks are shut out here: both external entities and entity
    expansion need a DTD, and arXiv's feed has none. The encoding must be UTF-8
    so that a DTD cannot hide from the byte check in another encoding.
    """
    if body[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in body[:64]:
        return False
    declared = re.search(rb"""<\?xml[^>]*encoding=["']([^"']+)["']""", body[:300])
    if declared and declared.group(1).lower() not in (b"utf-8", b"utf8"):
        return False
    try:
        body.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"<!DOCTYPE" not in body and b"<!ENTITY" not in body


def parse_feed(body: bytes) -> tuple[list[Work], str | None]:
    """An Atom feed as (works, error). arXiv reports a bad request as an entry titled "Error"."""
    if not _plain_xml(body):
        return [], "unexpected XML"
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        return [], f"unreadable XML: {exc}"
    works: list[Work] = []
    for e in root.findall("a:entry", _NS):
        title = squash(e.findtext("a:title", namespaces=_NS))
        ident = squash(e.findtext("a:id", namespaces=_NS))
        if title == "Error" or "/api/errors" in ident:
            return [], squash(e.findtext("a:summary", namespaces=_NS)) or "arXiv reported an error"
        m = _ABS.search(ident)
        if not m:
            continue
        base, version = m.group(1), m.group(2)
        doi = squash(e.findtext("arxiv:doi", namespaces=_NS)).lower() or None
        journal_ref = squash(e.findtext("arxiv:journal_ref", namespaces=_NS)) or None
        published = squash(e.findtext("a:published", namespaces=_NS))
        primary = e.find("arxiv:primary_category", _NS)
        pdf = next((ln.get("href") for ln in e.findall("a:link", _NS) if ln.get("title") == "pdf"), None)
        authors = [Author(name=squash(a.findtext("a:name", namespaces=_NS)))
                   for a in e.findall("a:author", _NS) if squash(a.findtext("a:name", namespaces=_NS))]
        works.append(Work(
            source=ARXIV, title=title, authors=authors,
            year=int(published[:4]) if published[:4].isdigit() else None,
            venue=journal_ref, abstract=squash(e.findtext("a:summary", namespaces=_NS)) or None,
            ids=Ids(doi=doi, arxiv=base),
            oa=OpenAccess(is_oa=True, license=None,
                          url=(pdf or f"https://arxiv.org/pdf/{base}{version or ''}").replace("http://", "https://")),
            extra={"version": version, "primary_category": primary.get("term") if primary is not None else None,
                   "journal_ref": journal_ref, "published": published,
                   "updated": squash(e.findtext("a:updated", namespaces=_NS)),
                   "comment": squash(e.findtext("arxiv:comment", namespaces=_NS)) or None}))
    return works, None


class ArxivClient:
    def __init__(self, transport):
        self.transport = transport
        self._memo: dict[str, Lookup] = {}       # answers this process already has, by versionless ID

    # -- by ID -----------------------------------------------------------------
    def by_id(self, arxiv_id: str) -> Lookup:
        """The latest version's record for one arXiv ID (a version suffix is ignored)."""
        parts = split_id(arxiv_id)
        if parts is None:
            return Lookup("error", reason="not an arXiv ID", source=ARXIV)
        base = parts[0]
        if base in self._memo:
            return self._memo[base]
        return self._fetch_ids([base], f"{API}?id_list={urllib.parse.quote(base, safe='/.')}")[base]

    def by_ids(self, arxiv_ids) -> dict[str, Lookup]:
        """Many IDs in few requests (20 per request). Later `by_id` calls reuse the answers."""
        out: dict[str, Lookup] = {}
        todo: list[str] = []
        for raw in arxiv_ids:
            parts = split_id(raw)
            if parts is None:
                out[raw] = Lookup("error", reason="not an arXiv ID", source=ARXIV)
            elif parts[0] in self._memo:
                out[parts[0]] = self._memo[parts[0]]
            elif parts[0] not in todo:
                todo.append(parts[0])
        todo.sort()                              # the same set of IDs is the same URL, so the cache answers it
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            if len(batch) == 1:
                url = f"{API}?id_list={urllib.parse.quote(batch[0], safe='/.')}"
            else:
                url = f"{API}?id_list={urllib.parse.quote(','.join(batch), safe='/.,')}&max_results={len(batch)}"
            out.update(self._fetch_ids(batch, url))
        return out

    def _fetch_ids(self, bases: list[str], url: str) -> dict[str, Lookup]:
        response = self.transport.get(url, accept=ACCEPT, purpose="arxiv: record by ID")
        if response.status == 400 and response.body:
            _, problem = parse_feed(response.body)
            return {b: Lookup("error", reason=problem or "HTTP 400", source=ARXIV) for b in bases}
        bad = answer(response, ARXIV, ACCEPT)
        if bad is not None:
            return {b: bad for b in bases}
        works, problem = parse_feed(response.body)
        if problem:
            return {b: Lookup("error", reason=problem, source=ARXIV) for b in bases}
        by_base = {w.ids.arxiv: w for w in works}
        out = {}
        for b in bases:
            w = by_base.get(b)
            out[b] = Lookup("ok", [w], source=ARXIV, from_cache=response.from_cache) if w else \
                Lookup("not_found", source=ARXIV, from_cache=response.from_cache)
            self._memo[b] = out[b]
        return out

    # -- by title --------------------------------------------------------------
    def search_title(self, title: str, max_results: int = 5) -> Lookup:
        """Records whose title holds these words as a phrase. The caller checks the match."""
        words = query_words(title)
        if not words:
            return Lookup("error", reason="empty title", source=ARXIV)
        query = urllib.parse.quote(f'ti:"{words}"', safe=":")
        response = self.transport.get(f"{API}?search_query={query}&max_results={int(max_results)}",
                                      accept=ACCEPT, purpose="arxiv: title search")
        if response.status == 400 and response.body:
            _, problem = parse_feed(response.body)
            return Lookup("error", reason=problem or "HTTP 400", source=ARXIV)
        bad = answer(response, ARXIV, ACCEPT)
        if bad is not None:
            return bad
        works, problem = parse_feed(response.body)
        if problem:
            return Lookup("error", reason=problem, source=ARXIV)
        return Lookup("ok" if works else "not_found", works, source=ARXIV, from_cache=response.from_cache)

    # -- by topic (workstream A) -----------------------------------------------
    def search(self, query: str, max_results: int = 10, years: tuple[int, int] | None = None) -> Lookup:
        """Records about these words, arXiv's relevance order.

        Every content word must appear somewhere in the record (`all:` covers title,
        abstract, authors and comments). A phrase query is not used: arXiv answers a
        long quoted phrase with nothing. At most TOPIC_WORDS words are sent.
        """
        words = topic_words(query)
        if not words:
            return Lookup("error", reason="empty query", source=ARXIV)
        expr = " AND ".join(f"all:{w}" for w in words)
        if years:
            expr += f" AND submittedDate:[{int(years[0])}01010000 TO {int(years[1])}12312359]"
        url = (f"{API}?search_query={urllib.parse.quote(expr, safe=':')}&sortBy=relevance"
               f"&max_results={max(1, min(100, int(max_results)))}")
        response = self.transport.get(url, accept=ACCEPT, purpose="arxiv: topic search")
        if response.status == 400 and response.body:
            _, problem = parse_feed(response.body)
            return Lookup("error", reason=problem or "HTTP 400", source=ARXIV)
        bad = answer(response, ARXIV, ACCEPT)
        if bad is not None:
            return bad
        works, problem = parse_feed(response.body)
        if problem:
            return Lookup("error", reason=problem, source=ARXIV)
        return Lookup("ok" if works else "not_found", works, source=ARXIV, from_cache=response.from_cache)


TOPIC_WORDS = 6
# Words arXiv's search ignores or that only narrow a query by chance. The Boolean words are dropped
# so a query can never be read as an operator.
_STOP = frozenset("a an and andnot are as at be by for from in into is it its of on or not the to via with "
                  "we our this that using based".split())


def topic_words(query: str) -> list[str]:
    """The content words of a topic query, lower case, first TOPIC_WORDS, no repeats."""
    out: list[str] = []
    for w in query_words(query).lower().split():
        if w not in _STOP and w not in out:
            out.append(w)
    return out[:TOPIC_WORDS]
