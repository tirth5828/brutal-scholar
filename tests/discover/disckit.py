"""Helpers for the discovery tests. Nothing here opens a socket.

fixtures/ holds answers recorded live on 2026-12-13 by record_fixtures.py (anonymous,
10 requests in all); ../sources/fixtures holds the 2026-12-04 recording the source
client tests use. `replay()` serves both.
"""
from __future__ import annotations

from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
FAILURES = FIXTURES / "failures"
FALLBACK = FIXTURES / "fallback"            # built offline: an arXiv query with no hits, then its fallback
SOURCE_FIXTURES = HERE.parent / "sources" / "fixtures"

TOPIC = "retrieval augmented generation"
# A dry-run query that found nothing on arXiv when every word was required (fixtures/fallback, -k 5, 2020-2025).
NO_HIT = "score fusion retrieval faithfulness monitor DPR BM25"
NO_HIT_ANY = ("(all:score OR all:fusion OR all:retrieval OR all:faithfulness OR all:monitor OR all:dpr OR all:bm25)"
              " AND submittedDate:[202001010000 TO 202512312359]")
NO_HIT_FIRST = "all:retrieval AND all:faithfulness AND all:monitor AND " + NO_HIT_ANY
DBLP_TITLE = "graph neural network oversmoothing"
ATTENTION_W = "W2626778328"
ATTENTION_PDF = "https://arxiv.org/pdf/1706.03762v7"


def replay(budget: int | None = None, extra: tuple = ()):
    """A ReplayTransport over both recordings and the `extra` fixture folders (such as FALLBACK).
    `budget` is OpenAlex's searches left (default: plenty)."""
    from brutal_scholar.http import UNLIMITED, ReplayTransport
    transport = ReplayTransport(FIXTURES, budget=UNLIMITED if budget is None else budget)
    for folder in (SOURCE_FIXTURES, *extra):
        for url, rec in ReplayTransport(folder).responses.items():
            transport.responses.setdefault(url, rec)
    return transport


def work(source: str, title: str, *, doi=None, arxiv=None, openalex=None, year=None, authors=("Ada Example",),
         abstract=None, venue=None, oa=None, extra=None):
    """A Work built by hand."""
    from brutal_scholar.model import Author, Ids
    from brutal_scholar.sources import Work
    return Work(source=source, title=title, authors=[Author(name=a) for a in authors], year=year, venue=venue,
                abstract=abstract, ids=Ids(doi=doi, arxiv=arxiv, openalex=openalex), oa=oa, extra=dict(extra or {}))


def lookup(source: str, *works):
    from brutal_scholar.sources import Lookup
    return Lookup("ok" if works else "not_found", list(works), source=source)


def make_pdf(path: Path, title: str = "Attention Is All You Need") -> bytes:
    """A small paper PDF (5 pages) and its bytes."""
    from helpers.pdfgen import make_paper
    make_paper(path, title=title, abstract="We propose a new simple network architecture based on attention. " * 3,
               intro="Recurrent models have long been the standard for sequence transduction. " * 6,
               arxiv_stamp="1706.03762v7")
    return path.read_bytes()


def add_entry(paths, *, title: str, doi=None, arxiv=None, kind="reference", author="Ashish Vaswani"):
    """Put one entry in the library, the way `add` does, and return its id."""
    from brutal_scholar.model import Author, Entry, Ids
    from brutal_scholar.store import Store
    entry = Entry(kind=kind, kind_confirmed=True, ids=Ids(doi=doi, arxiv=arxiv), title=title,
                  authors=[Author(name=author)])
    return Store(paths).create(entry).id


# --------------------------------------------------------------------------- fixtures
# Kept here, not in a conftest.py: tests/sources imports helpers with `from conftest import ...`,
# which a second conftest.py would shadow when both folders are collected in one run.
# Each test module imports the fixtures it uses from here.


@pytest.fixture
def paths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir).ensure()


@pytest.fixture
def use(monkeypatch):
    """use(transport): every `brutal-scholar sources ...` run in this test goes through `transport`."""
    def _use(transport):
        from brutal_scholar import discover
        monkeypatch.setattr(discover, "transport_for", lambda paths, config: transport)
        return transport
    return _use


@pytest.fixture
def no_transport(monkeypatch):
    """Fails the test if the command so much as builds a transport."""
    from brutal_scholar import discover

    def refuse(paths, config):
        raise AssertionError("a transport was built")
    monkeypatch.setattr(discover, "transport_for", refuse)
