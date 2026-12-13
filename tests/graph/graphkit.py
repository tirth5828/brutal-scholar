"""Helpers for the citation neighbourhood tests. Imported by name (`from graphkit import ...`).

Every OpenAlex answer here is written by hand and served by a ReplayTransport: nothing opens a socket.
"""
from __future__ import annotations

import json
import urllib.parse

from brutal_scholar.http import UNLIMITED, HttpResponse, ReplayTransport
from brutal_scholar.model import Author, Entry, Ids
from brutal_scholar.sources.openalex import BASE, SELECT
from brutal_scholar.store import Store

TARGET_DOI = "10.1000/zebra.2024.1"
TARGET_W = "W100"


def by_doi_url(doi: str) -> str:
    return f"{BASE}/works/doi:{urllib.parse.quote(doi.lower(), safe='/')}?select={SELECT}"


def by_id_url(wid: str) -> str:
    return f"{BASE}/works/{wid}?select={SELECT}"


def refs_url(wid: str, k: int = 200) -> str:
    return f"{BASE}/works?filter=cited_by:{wid}&sort=cited_by_count:desc&per_page={k}&select={SELECT}"


def cites_url(wid: str, k: int = 25) -> str:
    return f"{BASE}/works?filter=cites:{wid}&sort=cited_by_count:desc&per_page={k}&select={SELECT}"


def among_url(wids) -> str:
    return f"{BASE}/works?filter=openalex_id:{'|'.join(wids)}&select=id,referenced_works&per_page=50"


def oa(wid: str, title: str, *, doi: str | None = None, year: int = 2020, author: str = "Jane Doe",
       cited: int = 10) -> dict:
    """An OpenAlex work record, as the API returns it."""
    return {"id": f"https://openalex.org/{wid}", "doi": f"https://doi.org/{doi}" if doi else None, "title": title,
            "publication_year": year, "authorships": [{"author": {"display_name": author}}], "primary_location": {},
            "locations": [], "cited_by_count": cited}


def listing(*works, count: int | None = None) -> str:
    return json.dumps({"meta": {"count": len(works) if count is None else count}, "results": list(works)})


def reflists(mapping: dict) -> str:
    """An answer to the openalex_id filter: each work with its own referenced_works."""
    return json.dumps({"meta": {"count": len(mapping)},
                       "results": [{"id": f"https://openalex.org/{w}",
                                    "referenced_works": [f"https://openalex.org/{r}" for r in refs]}
                                   for w, refs in mapping.items()]})


class Metered(ReplayTransport):
    """A ReplayTransport whose OpenAlex budget goes down by one with every filter query it serves."""

    def get(self, url, *, accept="application/json", purpose=""):
        response = super().get(url, accept=accept, purpose=purpose)
        if url.startswith(BASE + "/works?") and self.budget < UNLIMITED:
            self.budget -= 1
        return response


class Down(ReplayTransport):
    """Every request fails as if the network were down."""

    def get(self, url, *, accept="application/json", purpose=""):
        self.requests.append({"url": url, "accept": accept, "purpose": purpose})
        return HttpResponse(url=url, accept=accept, error="network: URLError: down")


def serve(transport, url: str, body: str, status: int = 200) -> None:
    transport.add(url, status=status, body=body, headers={"Content-Type": "application/json"})


def target(transport, refs=(), *, count: int | None = None, wid: str = TARGET_W, doi: str = TARGET_DOI) -> None:
    """The entry's own work (looked up by DOI) and its references."""
    serve(transport, by_doi_url(doi), json.dumps(oa(wid, "Tracking Zebra Herds With Cheap Collars", doi=doi)))
    serve(transport, refs_url(wid), listing(*refs, count=count))


def add(paths, title: str = "Tracking Zebra Herds With Cheap Collars", *, kind: str = "own-paper",
        ids: Ids | None = None, author: str = "Ada Example") -> Entry:
    return Store(paths).create(Entry(title=title, kind=kind, kind_confirmed=True, authors=[Author(name=author)],
                                     year=2024, ids=ids if ids is not None else Ids(doi=TARGET_DOI)))


def urls(transport) -> list[str]:
    return [r["url"] for r in transport.requests]


def budget_spent() -> ReplayTransport:
    return ReplayTransport(budget=0)


def plenty() -> ReplayTransport:
    return ReplayTransport(budget=UNLIMITED)

