"""dblp: published papers by venue stream and year, and title words. SPARQL only. WORKSTREAM A owns this file.

The dblp search API and its web pages send any script an Anubis bot check, so they
are never used. The SPARQL endpoint (QLever) at sparql.dblp.org answers plain GET
requests; its robots.txt asks for a crawl delay of 10 s, which the transport keeps
(`http.HOST_INTERVAL`). dblp has no abstracts and no open-access flag. It stores
DOIs in upper case; the records here carry them normalised (lower case).

    client = DblpClient(transport)
    client.by_venue_year("conf/iclr", 2024, limit=50)   # -> list[Work]
    client.search_title("graph oversmoothing")          # -> list[Work]

Both list methods never raise on a network problem or a bad key: they return what
they have (often nothing) and leave the full answer in `client.last`, a Lookup whose
status is ok, not_found, deferred or error. Callers that need to tell "no papers"
from "dblp is resting" read `client.last` or call the `*_lookup` methods.

Only words made of letters, digits and spaces reach a query (see `sources.query_words`),
and a stream key is checked against a strict pattern, so nothing a caller passes can
change the shape of the SPARQL query.
"""
from __future__ import annotations

import re
import urllib.parse

from ..identity import normalise_ids
from ..model import Author, Ids
from . import Lookup, Work, answer, query_words, squash

DBLP = "dblp"
ENDPOINT = "https://sparql.dblp.org/sparql"
ACCEPT = "application/sparql-results+json"
STREAMS = "https://dblp.org/streams/"
REC = "https://dblp.org/rec/"
MAX_LIMIT = 200
TITLE_WORDS = 5                     # each word is a scan over 8M titles; more add time, not precision

_PREFIX = "PREFIX dblp: <https://dblp.org/rdf/schema#> "
_KINDS = ("conf", "journals", "series")
_KEY = re.compile(r"^(conf|journals|series)/[a-z0-9][a-z0-9_\-]*$")
_KEY_URL = re.compile(r"^(?:https?://)?(?:www\.)?dblp(?:\.uni-trier\.de|\.org|\.dagstuhl\.de)/(?:streams|db)/+", re.I)
_HOMONYM = re.compile(r"\s+\d{4}$")          # dblp tells people with one name apart as "Wei Wang 0001"
_ARXIV_EE = re.compile(r"arxiv\.org/abs/(.+?)(?:v\d+)?$", re.I)
_STOP = frozenset("a an and are as at be by for from in into is of on or the to via with".split())

# Per paper: the title, then what dblp may know. Authors come with their place in the byline
# ("2=Noam Shazeer"), so their order survives the GROUP_CONCAT, which keeps none.
_FIELDS = ("?p dblp:title ?title . "
           "OPTIONAL { ?p dblp:yearOfPublication ?year } "
           "OPTIONAL { ?p dblp:publishedIn ?venue } "
           "OPTIONAL { ?p dblp:doi ?doi } "
           "OPTIONAL { ?p dblp:primaryDocumentPage ?ee } "
           "OPTIONAL { ?p dblp:hasSignature ?s . ?s dblp:signatureOrdinal ?o ; dblp:signatureDblpName ?n } ")
_SELECT = ("SELECT ?p (SAMPLE(?title) AS ?t) (SAMPLE(?year) AS ?y) (SAMPLE(?venue) AS ?v) (SAMPLE(?doi) AS ?d) "
           "(SAMPLE(?ee) AS ?e) (GROUP_CONCAT(CONCAT(STR(?o), \"=\", ?n); SEPARATOR=\"|\") AS ?names) WHERE { ")


def normalise_stream_key(value: str) -> str | None:
    """`conf/iclr` from "iclr", "conf/iclr", "https://dblp.org/streams/conf/iclr" or a dblp `db/` URL.

    A bare name is taken as a conference. None when it is not a dblp stream key.
    """
    s = _KEY_URL.sub("", (value or "").strip()).strip().strip("/").lower()
    s = re.sub(r"/index(?:\.html)?$", "", s)
    if s in _KINDS:
        return None
    if "/" not in s:
        s = f"conf/{s}"
    return s if _KEY.match(s) else None


def _year_ok(year) -> bool:
    return isinstance(year, int) and not isinstance(year, bool) and 1900 <= year <= 2100


def _value(row: dict, name: str) -> str:
    cell = row.get(name)
    return str(cell.get("value") or "") if isinstance(cell, dict) else ""


def _authors(packed: str) -> list[Author]:
    """"2=Noam Shazeer|1=Ashish Vaswani" -> in byline order, duplicates dropped."""
    seen: dict[int, str] = {}
    loose: list[str] = []
    for part in (packed or "").split("|"):
        place, eq, name = part.partition("=")
        if not eq:
            place, name = "", place
        name = _HOMONYM.sub("", squash(name))
        if not name:
            continue
        if place.strip().isdigit():
            seen.setdefault(int(place), name)
        elif name not in loose:
            loose.append(name)
    names = [seen[k] for k in sorted(seen)] + [n for n in loose if n not in seen.values()]
    return [Author(name=n) for n in names]


def parse_row(row: dict) -> Work | None:
    """One SPARQL result row (one paper) as a Work."""
    if not isinstance(row, dict):
        return None
    iri = _value(row, "p")
    title = squash(_value(row, "t"))
    if not iri.startswith(REC) or not title:
        return None
    if title.endswith(".") and not title.endswith(".."):
        title = title[:-1]                       # dblp ends every title with a full stop
    year = _value(row, "y")[:4]
    ee = _value(row, "e")
    m = _ARXIV_EE.search(ee)
    ids = normalise_ids(Ids(doi=_value(row, "d") or None, arxiv=m.group(1) if m else None,
                            dblp=iri[len(REC):]))
    return Work(source=DBLP, title=title, authors=_authors(_value(row, "names")),
                year=int(year) if year.isdigit() else None, venue=squash(_value(row, "v")) or None,
                ids=ids, extra={"url": ee or None, "dblp_url": iri})


def parse_results(data) -> list[Work] | None:
    """The works in a SPARQL JSON answer, in its order; None when it is not one."""
    if not isinstance(data, dict) or not isinstance((data.get("results") or {}).get("bindings"), list):
        return None
    return [w for w in (parse_row(r) for r in data["results"]["bindings"]) if w is not None]


def query_url(sparql: str) -> str:
    return f"{ENDPOINT}?query={urllib.parse.quote(sparql, safe='')}&format=json"


def venue_year_query(key: str, year: int, limit: int) -> str:
    """The published papers of one stream in one year. Proceedings volumes themselves are left out."""
    inner = ("{ SELECT DISTINCT ?p WHERE { "
             f"?p dblp:publishedInStream <{STREAMS}{key}> ; dblp:yearOfPublication ?yy . "
             f"FILTER(STR(?yy) = \"{int(year)}\") FILTER NOT EXISTS {{ ?p a dblp:Editorship }} "
             f"}} ORDER BY ?p LIMIT {int(limit)} }} ")
    return _PREFIX + _SELECT + inner + _FIELDS + "} GROUP BY ?p ORDER BY ?p"


def title_words(text: str) -> list[str]:
    """The content words of a title query, lower case, longest (rarest) first, at most TITLE_WORDS."""
    words = [w for w in query_words(text).lower().split() if w not in _STOP]
    out: list[str] = []
    for w in words:
        if w not in out:
            out.append(w)
    return sorted(out, key=lambda w: (-len(w), out.index(w)))[:TITLE_WORDS]


def title_query(words: list[str], limit: int, years: tuple[int, int] | None = None) -> str:
    """Papers whose title holds every word; the newest of those found come first.

    The scan runs over every title in dblp, so it is kept lean (measured 2026-12-13: a
    four-word scan joined with the year and sorted before its LIMIT took over 30 s): the
    title is lower-cased once, the rarest word is tested first, and the year is joined
    only when a range was asked for. Which matches are taken is up to the endpoint.
    """
    tests = " && ".join(f"CONTAINS(?lt, \"{w}\")" for w in words)
    year = span = ""
    if years:
        year = " ; dblp:yearOfPublication ?yy"
        span = f" && STR(?yy) >= \"{int(years[0])}\" && STR(?yy) <= \"{int(years[1])}\""
    inner = (f"{{ SELECT DISTINCT ?p WHERE {{ ?p dblp:title ?tt{year} . BIND(LCASE(?tt) AS ?lt) "
             f"FILTER({tests}{span}) }} LIMIT {int(limit)} }} ")
    return _PREFIX + _SELECT + inner + _FIELDS + "} GROUP BY ?p ORDER BY DESC(?y) ?p"


class DblpClient:
    def __init__(self, transport):
        self.transport = transport
        self.last: Lookup = Lookup("not_found", source=DBLP)

    # -- the list API other workstreams call -----------------------------------
    def by_venue_year(self, stream_key: str, year: int, limit: int = 50) -> list[Work]:
        """Papers dblp lists for a venue stream (`conf/iclr`, `journals/jmlr`, or a bare `iclr`) in a year.

        Empty when dblp has none, has not indexed that year yet, is resting, or the key is
        malformed; `self.last` says which.
        """
        self.last = self.venue_year_lookup(stream_key, year, limit)
        return list(self.last.works)

    def search_title(self, words: str, limit: int = 10, years: tuple[int, int] | None = None) -> list[Work]:
        """Papers whose title holds all of these words (at most five are used), newest first."""
        self.last = self.title_lookup(words, limit, years)
        return list(self.last.works)

    # -- with the status -------------------------------------------------------
    def venue_year_lookup(self, stream_key: str, year: int, limit: int = 50) -> Lookup:
        key = normalise_stream_key(stream_key) if isinstance(stream_key, str) else None
        if key is None:
            return Lookup("error", reason="not a dblp stream key (like conf/iclr or journals/jmlr)", source=DBLP)
        if not _year_ok(year):
            return Lookup("error", reason="the year must be a whole number such as 2024", source=DBLP)
        limit = max(1, min(MAX_LIMIT, int(limit)))
        return self._ask(venue_year_query(key, year, limit), f"dblp: {key} {year}")

    def title_lookup(self, words: str, limit: int = 10, years: tuple[int, int] | None = None) -> Lookup:
        picked = title_words(words)
        if not picked:
            return Lookup("error", reason="no words to search with", source=DBLP)
        limit = max(1, min(MAX_LIMIT, int(limit)))
        return self._ask(title_query(picked, limit, years), "dblp: title words")

    def _ask(self, sparql: str, purpose: str) -> Lookup:
        response = self.transport.get(query_url(sparql), accept=ACCEPT, purpose=purpose)
        bad = answer(response, DBLP, ACCEPT)
        if bad is not None:
            return bad
        works = parse_results(response.json())
        if works is None:
            return Lookup("deferred", reason="unexpected answer", source=DBLP)
        return Lookup("ok" if works else "not_found", works, source=DBLP, from_cache=response.from_cache)
