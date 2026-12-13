"""Fixtures for the folder watcher (workstream K2). No test here makes a request: sources are off."""
import pytest

from brutal_scholar.config import Config, save_config
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


@pytest.fixture(autouse=True)
def _nothing_leaves_the_machine(data_dir):
    yield
    log = data_dir / "logs" / "outbound.jsonl"
    assert not log.exists() or not log.read_text(encoding="utf-8").strip(), "a watcher pass made a request"


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir)


@pytest.fixture
def papers(tmp_path):
    folder = tmp_path / "papers"
    folder.mkdir()
    return folder


@pytest.fixture
def drop(tmp_path):
    folder = tmp_path / "phone-drop"
    folder.mkdir()
    return folder


@pytest.fixture
def config(paths):
    """config(**fields) writes config.json with sources off."""
    def write(**fields):
        fields.setdefault("offline", True)
        save_config(paths, Config(**fields))
    return write


@pytest.fixture
def library(paths):
    def read():
        return [e for e in Store(paths).iter_entries() if not e.merged_into]
    return read

