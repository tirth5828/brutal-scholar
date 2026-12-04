"""Fixtures for the index, search, embedder and eval-harness tests (workstream E).

`lib` is a small library on disk with the FakeEmbedder. An entry's local text is
written as JSON ({"abstract", "intro"}) and `index.front` is patched to read it,
so a test states exactly which abstract and intro an entry has; the real
`text.front` has its own golden tests in its workstream.
"""
import json
from types import SimpleNamespace

import pytest

from idxkit import LONG, words

from brutal_scholar import index as index_mod
from brutal_scholar.embed import FakeEmbedder
from brutal_scholar.index import Index
from brutal_scholar.model import Author, Entry, Front, Ids
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


@pytest.fixture
def json_front(monkeypatch):
    """Local text is JSON here: {"abstract": ..., "intro": ...}."""
    def fake_front(md):
        d = json.loads(md)
        return Front(abstract=d.get("abstract", ""), intro=d.get("intro", ""))
    monkeypatch.setattr(index_mod, "front", fake_front)


@pytest.fixture
def lib(data_dir, json_front):
    paths = DataPaths(data_dir).ensure()
    store = Store(paths)

    def add(title="", *, abstract=None, front=None, authors=(), sha1="", path="", **fields):
        """Create an entry. `abstract` is the stored one; `front` is its local text ({"abstract", "intro"})."""
        entry = Entry(title=title, abstract=abstract, authors=[Author(name=a) for a in authors], **fields)
        entry = store.create(entry)
        if front is not None:
            store.write_text(entry.id, (sha1 or "0" * 12)[:12], "pypdf", json.dumps(front))
        return entry

    def index(embedder=None):
        return Index(paths, Store(paths), embedder or FakeEmbedder())

    def table():
        import lancedb
        return lancedb.connect(str(paths.index / "lance")).open_table(index_mod.TABLE)

    def rows(columns=("row_id", "entry_id", "tier", "ord", "text")):
        t = table()
        return t.search().select(list(columns)).limit(1_000_000).to_arrow().to_pylist()

    return SimpleNamespace(paths=paths, store=store, add=add, index=index, table=table, rows=rows,
                           Ids=Ids, data_dir=data_dir)


@pytest.fixture
def three(lib):
    """Three unrelated papers, each with an abstract and a three-chunk intro."""
    zebra = lib.add("Tracking Zebra Migration with Collars", authors=["Ada Lovelace", "Bo Sample"], year=2021,
                    venue="Journal of Savanna Ecology", kind="reference", projects=["herds"],
                    front={"abstract": "Zebra herds cross the savanna every season and satellite collars log "
                                       "their routes. " + LONG,
                           "intro": "zebra herds grazing rainfall fences crossing " + words(2400, "za")})
    quantum = lib.add("Error Mitigation for Shallow Quantum Circuits", authors=["Niels O'Brien"], year=2019,
                      venue="Physical Review Letters", kind="own-paper", projects=["O'Neil's lab", "my_project"],
                      front={"abstract": "Noise limits near-term quantum processors and superconducting qubits. " + LONG,
                             "intro": "quantum gates qubits noise extrapolation " + words(2400, "qa")})
    bread = lib.add("Fermentation Dynamics in Sourdough Starters", authors=["Cara Baker"], year=2023,
                    venue="Food Microbiology", kind="draft", projects=["myXproject"],
                    front={"abstract": "Sourdough starters host yeast and lactic acid bacteria in bread. " + LONG,
                           "intro": "sourdough yeast bacteria flour acidity " + words(2400, "sa")})
    return SimpleNamespace(zebra=zebra, quantum=quantum, bread=bread)
