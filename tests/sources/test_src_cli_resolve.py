"""`brutal-scholar resolve --pending`, in-process, on recorded answers."""
import pytest
from conftest import FIXTURES, CountingTransport
from test_src_resolver import ATTENTION, EMPTY_FEED, ZEBRA, arxiv_title

from brutal_scholar.http import ReplayTransport
from brutal_scholar.model import Entry, Ids
from brutal_scholar.paths import DataPaths
from brutal_scholar.sources import Sources
from brutal_scholar.store import Store


@pytest.fixture
def store(data_dir):
    return Store(DataPaths(data_dir).ensure())


@pytest.fixture
def library(store):
    """Four pending entries: an arXiv ID, a DOI, a draft and a title nobody has."""
    return {
        "arxiv": store.create(Entry(ids=Ids(arxiv="1706.03762"), title="Attention ls All You Need",
                                    title_source="pdf-largest-font")),
        "doi": store.create(Entry(ids=Ids(doi="10.18653/v1/n19-1423"), title="BERT")),
        "draft": store.create(Entry(kind="draft", title="My Unpublished Idea About Zebras")),
        "zebra": store.create(Entry(title=ZEBRA, resolve_state="deferred")),
    }


@pytest.fixture
def transport(monkeypatch):
    """Stand in for the real transport inside the command."""
    replay = ReplayTransport(FIXTURES)
    replay.add(arxiv_title(ZEBRA), body=EMPTY_FEED)
    monkeypatch.setattr("brutal_scholar.resolve.default_sources", lambda paths, config: Sources(replay))
    return replay


def test_resolve_pending_writes_entries_and_reports_counts(cli, store, library, transport):
    code, out = cli("resolve", "--pending")
    assert code == 0, out
    data = out["data"]
    assert data["counts"] == {"resolved": 2, "deferred": 0, "skipped": 1, "failed": 1, "local": 0}
    assert data["pending"] == data["considered"] == 4 and data["changed"] == 4 and data["offline"] is False
    assert "index sync" in " ".join(out["warnings"]) and "content_notice" in out

    attention = store.get(library["arxiv"].id)
    assert attention.resolve_state == "resolved" and attention.title == ATTENTION and attention.year == 2017
    assert attention.ids.openalex == "W2626778328" and attention.provenance["title"] == "arxiv"
    assert len(attention.authors) == 8 and attention.authors[0].orcid == "0000-0002-7794-2085"
    bert = store.get(library["doi"].id)
    assert bert.resolve_state == "resolved" and bert.title.startswith("BERT: Pre-training") and bert.oa.license == "cc-by"
    draft = store.get(library["draft"].id)
    assert draft.resolve_state == "skipped" and draft.title == "My Unpublished Idea About Zebras"
    assert store.get(library["zebra"].id).resolve_state == "failed"
    assert not any("Unpublished" in r["url"] for r in transport.requests)       # the draft's title stayed home

    # The output is Entry.summary() plus the state and a note: no abstract, no provenance, no file paths.
    shown = {e["id"]: e for e in data["entries"]}
    assert set(shown[attention.id]) == set(attention.summary()) | {"resolve_state", "note"}
    assert shown[attention.id]["title"] == ATTENTION and shown[draft.id]["resolve_state"] == "skipped"


def test_a_second_run_has_nothing_left_and_retry_looks_again(cli, library, transport):
    cli("resolve", "--pending")
    sent = len(transport.requests)
    code, out = cli("resolve", "--pending")
    assert code == 0 and out["data"]["considered"] == 0 and len(transport.requests) == sent
    code, out = cli("resolve", "--pending", "--retry")
    assert out["data"]["counts"] == {"resolved": 0, "deferred": 0, "skipped": 1, "failed": 1, "local": 0}
    assert out["data"]["changed"] == 0


def test_limit_takes_identified_entries_first(cli, store, library, transport):
    code, out = cli("resolve", "--pending", "--limit", "1")
    assert code == 0 and out["data"]["pending"] == 4 and out["data"]["considered"] == 1
    assert out["data"]["entries"][0]["id"] == library["arxiv"].id
    assert store.get(library["doi"].id).resolve_state == "local"                # untouched until the next run


def test_offline_contacts_nothing(cli, store, library, monkeypatch):
    def boom(paths, config):
        raise AssertionError("no transport may be built when offline")
    monkeypatch.setattr("brutal_scholar.resolve.default_sources", boom)
    code, out = cli("resolve", "--pending", "--offline")
    assert code == 0 and out["data"]["offline"] is True and "requests" not in out["data"]
    assert out["data"]["counts"]["deferred"] == 4 and out["data"]["counts"]["resolved"] == 0
    assert store.get(library["arxiv"].id).resolve_state == "deferred"
    cli("config", "set", "offline", "true")                                     # the researcher's own switch
    code, out = cli("resolve", "--pending")
    assert code == 0 and out["data"]["offline"] is True


def test_a_spent_budget_defers_title_only_entries_and_still_resolves_by_id(cli, store, library, monkeypatch):
    replay = ReplayTransport(FIXTURES, budget=0)
    monkeypatch.setattr("brutal_scholar.resolve.default_sources", lambda paths, config: Sources(replay))
    code, out = cli("resolve", "--pending")
    assert out["data"]["counts"] == {"resolved": 2, "deferred": 1, "skipped": 1, "failed": 0, "local": 0}
    assert out["data"]["openalex_searches_left"] == 0
    assert all("search" not in r["url"] for r in replay.requests)
    assert store.get(library["zebra"].id).resolve_state == "deferred"
    assert any("postponed" in w for w in out["warnings"])


def test_a_dead_network_defers_everything_without_an_error(cli, library, monkeypatch):
    dead = CountingTransport()
    monkeypatch.setattr("brutal_scholar.resolve.default_sources", lambda paths, config: Sources(dead))
    code, out = cli("resolve", "--pending")
    assert code == 0 and out["ok"] is True
    assert out["data"]["counts"] == {"resolved": 0, "deferred": 3, "skipped": 1, "failed": 0, "local": 0}


def test_several_arxiv_ids_are_fetched_in_one_request(cli, store, monkeypatch):
    store.create(Entry(ids=Ids(arxiv="1810.04805"), title="BERT"))
    store.create(Entry(ids=Ids(arxiv="2005.11401"), title="RAG"))
    replay = ReplayTransport(FIXTURES)
    for arxiv_id in ("1810.04805", "2005.11401"):                               # OpenAlex down: arXiv is enough
        replay.add(f"https://api.openalex.org/works/doi:10.48550/arxiv.{arxiv_id}?select="
                   + __import__("brutal_scholar.sources.openalex", fromlist=["SELECT"]).SELECT,
                   status=0, error="network: URLError: down")
    monkeypatch.setattr("brutal_scholar.resolve.default_sources", lambda paths, config: Sources(replay))
    code, out = cli("resolve", "--pending")
    assert out["data"]["counts"]["resolved"] == 2
    arxiv_requests = [r["url"] for r in replay.requests if "arxiv.org" in r["url"]]
    assert arxiv_requests == ["https://export.arxiv.org/api/query?id_list=1810.04805,2005.11401&max_results=2"]


def test_named_entries_and_usage_errors(cli, store, library, transport):
    code, out = cli("resolve", library["doi"].slug)
    assert code == 0 and out["data"]["considered"] == 1 and out["data"]["counts"]["resolved"] == 1
    code, out = cli("resolve")
    assert code == 2 and out["error"]["code"] == "USAGE"
    code, out = cli("resolve", "--pending", "--limit", "0")
    assert code == 2
    code, out = cli("resolve", "e-doesnotexist")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"


def test_hostile_text_from_a_source_reaches_the_agent_cleaned(cli, store, monkeypatch):
    """A source record is somebody else's text: control and invisible characters never reach the output."""
    entry = store.create(Entry(ids=Ids(doi="10.5555/hostile"), title="x"))
    replay = ReplayTransport()
    body = ('{"id": "https://openalex.org/W1", "doi": "https://doi.org/10.5555/hostile", '
            '"title": "A Title\\u202e With\\u200b Hidden\\u0007 Marks", "publication_year": 2020, '
            '"authorships": [{"author": {"display_name": "Eve\\u200b Mallory"}}]}')            # hand-written
    select = __import__("brutal_scholar.sources.openalex", fromlist=["SELECT"]).SELECT
    replay.add(f"https://api.openalex.org/works/doi:10.5555/hostile?select={select}", body=body)
    monkeypatch.setattr("brutal_scholar.resolve.default_sources", lambda paths, config: Sources(replay))
    code, out = cli("resolve", entry.id)
    assert code == 0 and out["data"]["counts"]["resolved"] == 1
    text = str(out["data"])
    assert "‮" not in text and "​" not in text and "\x07" not in text
    assert out["data"]["entries"][0]["title"] == "A Title With Hidden Marks"
