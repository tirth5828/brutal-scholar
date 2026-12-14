"""Source clients: arXiv, OpenAlex and Crossref, with no key. WORKSTREAM C owns this package.

Each client takes a Transport (contracts.Transport) and answers with a `Lookup`
holding normalised `Work` records. A client never raises on a network problem:
the Lookup's status says what happened.

    status      meaning
    ok          the source answered and `works` holds what it had
    not_found   the source answered and has no such work
    deferred    not asked or not answered for now (budget, rate limit, block page,
                network down, server error); `reason` says which. Try again later.
    error       the request itself was wrong (a malformed ID); trying again cannot help

Callers ask `http.may_lookup` before calling a client. The clients send only
identifiers and short title queries.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

from ..http import classify
from ..model import Author, Ids, OpenAccess, Resolved

ARXIV, OPENALEX, CROSSREF = "arxiv", "openalex", "crossref"

_DEFERRED = {"rate_limited": "rate limited", "blocked": "blocked by a bot check", "network_error": "network down",
             "cooling_off": "source resting after a refusal", "offline": "offline",
             "needs_auth_or_forbidden": "refused by the source", "server_error": "source error",
             "unknown": "unexpected answer"}


@dataclass
class Work:
    """One record from one source, normalised."""
    source: str
    title: str = ""
    authors: list[Author] = field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    abstract: str | None = None
    ids: Ids = field(default_factory=Ids)
    oa: OpenAccess | None = None
    extra: dict = field(default_factory=dict)    # source-specific: cited_by_count, version, primary_category, ...

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ids"] = {k: v for k, v in d["ids"].items() if v}
        return d

    def to_resolved(self) -> Resolved:
        """This record alone as a Resolved, every field credited to its source."""
        sources = {name: self.source for name, value in (
            ("title", self.title), ("authors", self.authors), ("venue", self.venue), ("year", self.year),
            ("abstract", self.abstract), ("oa", self.oa)) if value}
        return Resolved(state="resolved", ids=self.ids, title=self.title or None, authors=list(self.authors),
                        venue=self.venue, year=self.year, abstract=self.abstract, oa=self.oa, sources=sources)


@dataclass
class Lookup:
    status: str = "not_found"                    # ok | not_found | deferred | error
    works: list[Work] = field(default_factory=list)
    reason: str = ""
    source: str = ""
    from_cache: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "ok" and bool(self.works)

    @property
    def work(self) -> Work | None:
        return self.works[0] if self.works else None


def answer(response, source: str, accept: str = "application/json") -> Lookup | None:
    """Turn a response that is not a usable answer into a Lookup; None when the body should be parsed."""
    outcome, reason = classify(response, accept)
    if outcome == "ok":
        return None
    if outcome == "not_found":
        return Lookup("not_found", source=source, from_cache=response.from_cache)
    if outcome in ("client_error", "refused"):
        return Lookup("error", reason=reason or f"HTTP {response.status}", source=source)
    return Lookup("deferred", reason=_deferred_reason(outcome, response), source=source)


_RESTING = re.compile(r"^cooling-off: \S+ ([a-z ]+), (\d+) s left$")


def _deferred_reason(outcome: str, response) -> str:
    """Why a source is deferred, in a few words. A host resting says why it rests and for how long
    ("source resting (server error, 287 s left)"); a server error gives its status."""
    if outcome == "cooling_off":
        m = _RESTING.match(getattr(response, "error", "") or "")
        return f"source resting ({m.group(1)}, {m.group(2)} s left)" if m else "source resting"
    if outcome == "server_error" and response.status:
        return f"source error (HTTP {response.status})"
    return _DEFERRED.get(outcome, outcome)


def budget_left(transport, host: str) -> int | None:
    """What the transport says is left of a host's budget; None when it keeps no budget."""
    fn = getattr(transport, "budget_left", None)
    return fn(host) if callable(fn) else None


def squash(text: str | None) -> str:
    """Collapse whitespace."""
    return re.sub(r"\s+", " ", text or "").strip()


def query_words(title: str, limit: int = 300) -> str:
    """A title as plain words for a search box: punctuation becomes spaces.

    Colons, quotes and brackets are query syntax at arXiv and OpenAlex, and a
    hyphenated word matches only when it is split the way the source split it.
    """
    text = unicodedata.normalize("NFKC", title or "")
    text = "".join(ch if ch.isalnum() else " " for ch in text)
    return squash(text)[:limit].strip()


from .arxiv import ArxivClient          # noqa: E402  (the clients import the types above)
from .crossref import CrossrefClient    # noqa: E402
from .openalex import OpenAlexClient    # noqa: E402


class Sources:
    """The three clients over one transport. Build with `resolve.default_sources(paths, config)`."""

    def __init__(self, transport):
        self.transport = transport
        self.arxiv = ArxivClient(transport)
        self.openalex = OpenAlexClient(transport)
        self.crossref = CrossrefClient(transport)


__all__ = ["ARXIV", "OPENALEX", "CROSSREF", "Work", "Lookup", "Sources", "ArxivClient", "OpenAlexClient",
           "CrossrefClient", "answer", "budget_left", "squash", "query_words"]
