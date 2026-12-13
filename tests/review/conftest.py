"""Shared fixtures for the reviewer tests. Nothing here touches the network."""
from pathlib import Path

import pytest

SOURCE_FIXTURES = Path(__file__).resolve().parents[1] / "sources" / "fixtures"


@pytest.fixture
def paths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir)


@pytest.fixture
def drafts(tmp_path):
    """A folder for drafts with a space and a non-ASCII letter in its name."""
    d = tmp_path / "My Drafts Ü"
    d.mkdir()
    return d


@pytest.fixture
def replay():
    from brutal_scholar.http import ReplayTransport
    return ReplayTransport(SOURCE_FIXTURES)


class CountingTransport:
    """A transport that must not be used: it counts every call."""

    def __init__(self):
        self.calls = []

    def get(self, url, *, accept="application/json", purpose=""):
        from brutal_scholar.http import HttpResponse
        self.calls.append(url)
        return HttpResponse(url=url, accept=accept, error="network: counted")

    def budget_left(self, host):
        return 10 ** 9


@pytest.fixture
def counting():
    return CountingTransport()
