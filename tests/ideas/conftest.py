"""Fixtures for the idea bank (workstream E). Every test here also checks that nothing left the machine."""
import io
import sys

import pytest

from brutal_scholar import ideas
from brutal_scholar.config import Config, save_config
from brutal_scholar.model import Author, Entry
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


@pytest.fixture(autouse=True)
def _nothing_leaves_the_machine(data_dir):
    yield
    log = data_dir / "logs" / "outbound.jsonl"
    assert not log.exists() or not log.read_text(encoding="utf-8").strip(), "an idea command made a request"


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir)


@pytest.fixture
def stdin(monkeypatch):
    """stdin(b"...") or stdin("...") feeds standard input as raw bytes."""
    def feed(data):
        raw = data.encode("utf-8") if isinstance(data, str) else data
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8", newline=""))
    return feed


@pytest.fixture
def new_idea(cli, stdin):
    """new_idea(text, mode) -> the new idea's id, through the command."""
    def make(text="A seed about tracking zebra migration with collars", mode="full"):
        stdin(text)
        code, out = cli("idea", "intake", "--text", "-", "--mode", mode)
        assert code == 0, out
        return out["data"]["id"]
    return make


@pytest.fixture
def artifact(paths):
    """artifact(idea_id, name, text) writes a stage file into the idea's folder."""
    def put(idea_id, name, text="written by a skill\n"):
        f = paths.ideas / idea_id / name
        f.write_text(text, encoding="utf-8", newline="\n")
        return f
    return put


@pytest.fixture
def force(paths):
    """force(idea_id, **meta) edits idea.md directly, as a hand edit or an earlier run would have left it."""
    def edit(idea_id, **meta):
        idea = ideas.load(paths, idea_id)
        for k, v in meta.items():
            idea.meta[k] = v
        ideas.save(idea, ideas.utc_now())
        return ideas.load(paths, idea_id)
    return edit


@pytest.fixture
def config(paths):
    """config(**fields) writes the data folder's config.json."""
    def write(**fields):
        save_config(paths, Config(**fields))
    return write


@pytest.fixture
def entry(paths):
    """entry(title, kind, abstract, created) -> a stored library entry."""
    store = Store(paths)

    def make(title, kind="reference", abstract=None, created="", **fields):
        return store.create(Entry(title=title, kind=kind, abstract=abstract, created=created,
                                  authors=[Author(name="Ada Example")], **fields))
    return make
