"""Helpers for the venue tests: the fixtures, a dblp stand-in and a transport that is down.

Nothing here opens a socket. fixtures/ holds ccfddl's two files recorded once on
2026-12-13 and trimmed to 12 series (record_fixtures.py), and dblp-iclr-2025.json,
the synthetic answer of the dblp stand-in (workstream A's client is not merged yet), and
dblp-acl-2024-mixed.json, a synthetic edition whose records come from the main volume and
from Findings, demo, industry, student and workshop tracks.
"""
import copy
import json
from datetime import date
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 13)
CONF_FIXTURE = FIXTURES / "ccfddl__conference-allconf-json__eece57f3.json"
ACC_FIXTURE = FIXTURES / "ccfddl__conference-allacc-json__5b76b8cd.json"


def ccfddl_conf() -> list:
    return json.loads(json.loads(CONF_FIXTURE.read_text(encoding="utf-8"))["body"])


def ccfddl_acc() -> list:
    return json.loads(json.loads(ACC_FIXTURE.read_text(encoding="utf-8"))["body"])


def edited_conf(key: str, year: int, **timeline) -> list:
    """ccfddl's conference list with one edition's first round changed (None removes a field)."""
    data = copy.deepcopy(ccfddl_conf())
    for s in data:
        if s["conference_key"].split("/")[-1] == key:
            for c in s["confs"]:
                if c["year"] == year:
                    for name, value in timeline.items():
                        if value is None:
                            c["timeline"][0].pop(name, None)
                        else:
                            c["timeline"][0][name] = value
    return data


MIXED_FIXTURE = FIXTURES / "dblp-acl-2024-mixed.json"


class FakeDblp:
    """Stands in for workstream A's DblpClient: `by_venue_year(stream_key, year, limit) -> list[Work]`."""

    def __init__(self, papers=None, error=None):
        self.calls = []
        self.error = error
        self.papers = papers if papers is not None else json.loads(
            (FIXTURES / "dblp-iclr-2025.json").read_text(encoding="utf-8"))

    def by_venue_year(self, stream_key, year, limit):
        from brutal_scholar.model import Author, Ids
        from brutal_scholar.sources import Work
        self.calls.append((stream_key, year, limit))
        if self.error:
            raise self.error
        return [Work(source="dblp", title=p["title"], authors=[Author(name=a) for a in p["authors"]],
                     year=p["year"], venue=p["venue"], ids=Ids(**p["ids"]),
                     extra={"url": p["url"]} if p.get("url") else {})
                for p in self.papers[:limit]]


class DownTransport:
    """ccfddl unreachable: every request comes back as a network failure, and is counted."""

    def __init__(self):
        self.requests = []

    def get(self, url, *, accept="application/json", purpose=""):
        from brutal_scholar.http import HttpResponse
        self.requests.append(url)
        return HttpResponse(url=url, accept=accept, error="network: down in this test")

    def budget_left(self, host):
        return 10 ** 9


