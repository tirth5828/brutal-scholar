"""Fixtures for the Zotero tests (workstream K2).

`zotero(routes)` puts a fake Zotero behind the real ZoteroLocalTransport for every command run in the
test. After each test, every request sent to it must have been a plain GET with no body: nothing is
ever written to Zotero.
"""
import pytest
from zotkit import FakeZotero

from brutal_scholar import zotero as zotero_mod
from brutal_scholar.config import Config, save_config
from brutal_scholar.http import ZoteroLocalTransport
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir)


@pytest.fixture
def config(paths):
    """config(**fields) writes config.json; sources are off unless a test turns them on."""
    def write(**fields):
        fields.setdefault("offline", True)
        save_config(paths, Config(**fields))
    write()
    return write


@pytest.fixture
def zotero(monkeypatch, paths):
    made = []

    def install(routes=None, down=None):
        fake = FakeZotero(routes, down=down)
        made.append(fake)
        monkeypatch.setattr(zotero_mod, "transport_for", lambda p: ZoteroLocalTransport(p, opener=fake))
        return fake
    yield install
    for fake in made:
        for request in fake.requests:
            assert request.get_method() == "GET" and request.data is None, "something was written to Zotero"


@pytest.fixture
def library(paths):
    def read():
        return [e for e in Store(paths).iter_entries() if not e.merged_into]
    return read
