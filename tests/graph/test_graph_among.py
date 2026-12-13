"""`graph among`: which of an entry's references cite each other, in as few requests as possible."""
import json

from graphkit import Metered, add, among_url, oa, plenty, reflists, serve, target, urls

from brutal_scholar.http import UNLIMITED
from brutal_scholar.model import Ids
from brutal_scholar.sources.openalex import BASE

REFS = (oa("W1", "Transformers", year=2017), oa("W2", "BERT", year=2019), oa("W3", "GPT-2", year=2019),
        oa("W4", "An Unrelated Survey", year=2010))


def _write_refs(paths, entry, n: int) -> list[str]:
    """A refs.json with n references W1..Wn, as `graph refs` writes it."""
    wids = [f"W{i}" for i in range(1, n + 1)]
    doc = {"schema": 1, "entry": entry.id, "work": "W100", "looked_up_by": "W100", "fetched": "2026-12-13T00:00:00+00:00",
           "total": n, "complete": True,
           "refs": [{"ids": {"openalex": w}, "title": f"Reference {w}", "year": 2020, "first_author": "A. Author",
                     "in_library": None} for w in wids]}
    (paths.library / entry.slug / "refs.json").write_text(json.dumps(doc), encoding="utf-8")
    return wids


def test_references_that_cite_each_other_in_one_request(cli, paths, use):
    entry = add(paths)
    bert = add(paths, "BERT: Pre-training of Deep Bidirectional Transformers", kind="reference", ids=Ids(openalex="W2"))
    transport = use(plenty())
    target(transport, REFS)
    serve(transport, among_url(["W1", "W2", "W3", "W4"]),
          reflists({"W1": ["W999"], "W2": ["W1", "W888"], "W3": ["W1", "W2"], "W4": []}))
    code, out = cli("graph", "among", entry.id)
    assert code == 0, out
    data = out["data"]
    assert data["refs"] == 4 and data["checked"] == 4 and data["requests"] == 1 and data["deferred"] == []
    pairs = [(p["citing"]["openalex"], p["cited"]["openalex"]) for p in data["pairs"]]
    assert pairs == [("W2", "W1"), ("W3", "W1"), ("W3", "W2")]
    assert data["pairs"][0]["citing"] == {"title": "BERT", "year": 2019, "openalex": "W2", "in_library": bert.slug}
    top = data["cited_within"][0]
    assert top["openalex"] == "W1" and top["cited_by_refs"] == 2 and top["title"] == "Transformers"
    assert [u for u in urls(transport) if "openalex_id" in u] == [among_url(["W1", "W2", "W3", "W4"])]
    assert (paths.library / entry.slug / "refs.json").is_file()           # the references were stored on the way


def test_the_stored_refs_are_used_and_batched_fifty_to_a_request(cli, paths, use):
    entry = add(paths)
    wids = _write_refs(paths, entry, 120)
    transport = use(plenty())
    for batch in (wids[:50], wids[50:100], wids[100:]):
        serve(transport, among_url(batch), reflists({w: ["W1"] for w in batch}))
    code, out = cli("graph", "among", entry.id)
    assert code == 0, out
    assert out["data"]["requests"] == 3 and len(transport.requests) == 3 and out["data"]["checked"] == 120
    assert out["data"]["cited_within"][0] == {"title": "Reference W1", "year": 2020, "openalex": "W1",
                                              "in_library": None, "cited_by_refs": 119}


def test_when_the_budget_runs_out_it_returns_what_it_has_and_what_was_deferred(cli, paths, use):
    entry = add(paths)
    wids = _write_refs(paths, entry, 120)
    transport = use(Metered(budget=1))
    serve(transport, among_url(wids[:50]), reflists({"W2": ["W1"], "W3": ["W2"]}))
    code, out = cli("graph", "among", entry.id)
    assert code == 0 and out["ok"], out
    data = out["data"]
    assert data["requests"] == 1 and len(transport.requests) == 1
    assert [(p["citing"]["openalex"], p["cited"]["openalex"]) for p in data["pairs"]] == [("W2", "W1"), ("W3", "W2")]
    (deferred,) = data["deferred"]
    assert deferred["source"] == "openalex" and "budget" in deferred["reason"] and deferred["works"] == wids[50:]
    assert any("Deferred" in w or "deferred" in w for w in out["warnings"])


def test_a_refused_request_defers_the_rest(cli, paths, use):
    entry = add(paths)
    wids = _write_refs(paths, entry, 60)
    transport = use(plenty())
    serve(transport, among_url(wids[:50]), "{}", status=429)
    code, out = cli("graph", "among", entry.id)
    assert code == 0 and out["data"]["pairs"] == [] and out["data"]["deferred"][0]["works"] == wids
    assert len(transport.requests) == 1                     # a rate-limited source is not asked again in this run


def test_references_without_an_openalex_id_are_listed_as_unchecked(cli, paths, use):
    entry = add(paths)
    _write_refs(paths, entry, 2)
    f = paths.library / entry.slug / "refs.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc["refs"].append({"ids": {"doi": "10.1/old"}, "title": "An Old Book", "year": 1990, "first_author": "B",
                        "in_library": None})
    f.write_text(json.dumps(doc), encoding="utf-8")
    transport = use(plenty())
    serve(transport, among_url(["W1", "W2"]), reflists({"W1": [], "W2": ["W1"]}))
    code, out = cli("graph", "among", entry.id)
    assert code == 0 and out["data"]["unchecked"] == ["An Old Book"] and len(out["data"]["pairs"]) == 1


def test_no_references_means_no_request(cli, paths, use):
    entry = add(paths)
    _write_refs(paths, entry, 0)
    transport = use(plenty())
    code, out = cli("graph", "among", entry.id)
    assert code == 0 and out["data"]["pairs"] == [] and out["data"]["requests"] == 0 and transport.requests == []


def test_the_batch_query_counts_against_the_openalex_budget(paths):
    """The client asks the budget before the request and sends one filter query for up to 50 works."""
    from brutal_scholar.sources.openalex import OpenAlexClient
    transport = Metered(budget=0)
    lookup = OpenAlexClient(transport).referenced_works(["W1", "W2"])
    assert lookup.status == "deferred" and transport.requests == []
    transport = Metered(budget=UNLIMITED)
    serve(transport, among_url(["W1", "W2"]), reflists({"W1": ["W2", "W5"], "W2": []}))
    lookup = OpenAlexClient(transport).referenced_works(["https://openalex.org/W1", "w2"])
    assert lookup.ok and {w.ids.openalex: w.extra["referenced_works"] for w in lookup.works} == {"W1": ["W2", "W5"],
                                                                                                    "W2": []}
    assert transport.requests[0]["url"].startswith(BASE + "/works?filter=openalex_id:W1|W2&")
