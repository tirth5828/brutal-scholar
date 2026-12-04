"""Fixtures for the entry store and identity tests (workstream A)."""
import pytest

from brutal_scholar.model import Author, Entry, Ids
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir).ensure()


@pytest.fixture
def store(paths):
    return Store(paths)


@pytest.fixture
def fresh(paths):
    """A new Store over the same data folder, as a second run of the command would have."""
    return lambda: Store(paths)


@pytest.fixture
def make(store):
    """make(title, ...) -> a stored entry."""
    def _make(title="Tracking Zebra Migration with Low-Cost Collars", *, author="Ada Example", year=2024,
              files=(), body="", **fields):
        ids = fields.pop("ids", None) or Ids()
        return store.create(Entry(title=title, authors=[Author(name=author)] if author else [], year=year,
                                  ids=ids, files=list(files), body=body, **fields))
    return _make
