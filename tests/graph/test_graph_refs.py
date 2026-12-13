"""`graph refs` and `graph cited-by`: the works an entry cites (kept in refs.json) and the works citing it."""
import json

import pytest
from graphkit import (TARGET_DOI, TARGET_W, Down, add, budget_spent, by_id_url, cites_url, listing, oa, plenty,
                      refs_url, serve, target, urls)

from brutal_scholar.model import Ids


def _refs_file(paths, entry):
    return paths.library / entry.slug / "refs.json"


REFS = (oa("W1", "Deep Residual Learning", doi="10.1/resnet", year=2016, author="Kaiming He", cited=900),
        oa("W2", "Adam: A Method for Stochastic Optimization", year=2015, author="Diederik Kingma", cited=800),
        oa("W3", "Dropout", doi="10.1/dropout", year=2014, author="Nitish Srivastava", cited=700))


def test_refs_are_looked_up_stored_and_marked_when_in_the_library(cli, paths, use):
    entry = add(paths)
    known = add(paths, "Deep Residual Learning For Image Recognition", kind="reference",
                ids=Ids(doi="10.1/resnet"), author="Kaiming He")
    transport = use(plenty())
    target(transport, REFS)
    code, out = cli("graph", "refs", entry.slug)
    assert code == 0, out
    data = out["data"]
    assert data["entry"] == entry.id and data["work"] == TARGET_W and data["from_file"] is False
    assert data["count"] == 3 and data["total"] == 3 and data["complete"] is True and data["in_library"] == 1
    first = data["refs"][0]
    assert first == {"ids": {"doi": "10.1/resnet", "openalex": "W1"}, "title": "Deep Residual Learning",
                     "year": 2016, "first_author": "Kaiming He", "in_library": known.slug}
    assert [r["in_library"] for r in data["refs"]] == [known.slug, None, None]
    stored = json.loads(_refs_file(paths, entry).read_text(encoding="utf-8"))
    assert stored["entry"] == entry.id and stored["work"] == TARGET_W and stored["refs"] == data["refs"]
    assert stored["looked_up_by"] == TARGET_DOI and stored["fetched"]
    assert len(transport.requests) == 2 and all(r["purpose"].startswith("graph ") for r in transport.requests)


def test_stored_refs_are_read_without_a_request_until_refreshed(cli, paths, use):
    entry = add(paths)
    transport = use(plenty())
    target(transport, REFS)
    assert cli("graph", "refs", entry.id)[0] == 0
    sent = len(transport.requests)
    later = add(paths, "Dropout: A Simple Way To Prevent Overfitting", kind="reference", ids=Ids(doi="10.1/dropout"))
    code, out = cli("graph", "refs", entry.id)
    assert code == 0 and out["data"]["from_file"] is True and len(transport.requests) == sent
    assert out["data"]["refs"][2]["in_library"] == later.slug          # marked again from the library as it is now
    code, out = cli("graph", "refs", entry.id, "--refresh")
    assert code == 0 and out["data"]["from_file"] is False and len(transport.requests) == sent + 2


def test_the_openalex_id_is_used_first(cli, paths, use):
    entry = add(paths, ids=Ids(doi=TARGET_DOI, openalex="W100"))
    transport = use(plenty())
    serve(transport, by_id_url("W100"), json.dumps(oa("W100", "Tracking Zebra Herds With Cheap Collars")))
    serve(transport, refs_url("W100"), listing(*REFS))
    code, out = cli("graph", "refs", entry.id)
    assert code == 0 and urls(transport)[0] == by_id_url("W100")


@pytest.mark.parametrize("action", [("refs",), ("cited-by",), ("among",)])
def test_an_entry_with_no_identifier_gets_a_clear_error_and_sends_nothing(cli, paths, no_transport, action):
    entry = add(paths, "A Reference Known Only By Its Title", kind="reference", ids=Ids())
    code, out = cli("graph", *action, entry.id)
    assert code == 1 and out["error"]["code"] == "NO_IDENTIFIER"
    assert "DOI" in out["error"]["message"] and "resolve" in out["error"]["fix"]


def test_a_draft_is_never_looked_up(cli, paths, no_transport):
    entry = add(paths, "My Unpublished Draft", kind="draft", ids=Ids(doi="10.1/leaked"))
    for action in ("refs", "cited-by", "among"):
        code, out = cli("graph", action, entry.id)
        assert code == 1 and out["error"]["code"] == "NOT_PUBLIC" and out["error"]["fix"]


def test_offline_sends_nothing_and_says_so(cli, paths, no_transport, offline):
    entry = add(paths)
    for action in ("refs", "cited-by", "among"):
        code, out = cli("graph", action, entry.id)
        assert code == 0 and out["data"]["deferred"][0]["reason"].startswith("offline"), out
        assert out["warnings"]
    assert not _refs_file(paths, entry).exists()


def test_a_spent_budget_defers_and_keeps_the_stored_refs(cli, paths, use):
    entry = add(paths)
    transport = use(plenty())
    target(transport, REFS)
    assert cli("graph", "refs", entry.id)[0] == 0
    before = _refs_file(paths, entry).read_text(encoding="utf-8")
    spent = use(budget_spent())
    target(spent, REFS)
    code, out = cli("graph", "refs", entry.id, "--refresh")
    assert code == 0 and out["data"]["deferred"] and out["data"]["from_file"] is True
    assert out["data"]["count"] == 3 and any("Deferred" in w or "deferred" in w for w in out["warnings"])
    assert refs_url(TARGET_W) not in urls(spent)
    assert _refs_file(paths, entry).read_text(encoding="utf-8") == before


def test_a_spent_budget_with_nothing_stored_returns_an_empty_answer(cli, paths, use):
    entry = add(paths)
    target(use(budget_spent()), REFS)
    code, out = cli("graph", "refs", entry.id)
    assert code == 0 and out["data"]["refs"] == [] and out["data"]["deferred"]
    assert not _refs_file(paths, entry).exists()


def test_the_network_down_is_a_deferral_not_a_failure(cli, paths, use):
    entry = add(paths)
    use(Down())
    for action in ("refs", "cited-by", "among"):
        code, out = cli("graph", action, entry.id)
        assert code == 0 and out["data"]["deferred"], (action, out)


def test_a_work_openalex_does_not_know(cli, paths, use):
    from graphkit import by_doi_url
    entry = add(paths)
    transport = use(plenty())
    serve(transport, by_doi_url(TARGET_DOI), "{}", status=404)
    code, out = cli("graph", "refs", entry.id)
    assert code == 0 and out["data"]["found"] is False and out["data"]["refs"] == []
    assert any("OpenAlex" in w for w in out["warnings"]) and not _refs_file(paths, entry).exists()


def test_more_references_than_one_page_are_marked_incomplete(cli, paths, use):
    entry = add(paths)
    target(use(plenty()), REFS, count=250)
    code, out = cli("graph", "refs", entry.id)
    assert code == 0 and out["data"]["complete"] is False and out["data"]["total"] == 250
    assert any("250" in w for w in out["warnings"])


def test_a_damaged_refs_file_is_looked_up_again(cli, paths, use):
    entry = add(paths)
    _refs_file(paths, entry).write_text("{not json", encoding="utf-8")
    target(use(plenty()), REFS)
    code, out = cli("graph", "refs", entry.id)
    assert code == 0 and out["data"]["from_file"] is False and out["data"]["count"] == 3


def test_cited_by_lists_who_cites_the_entry_library_marked(cli, paths, use):
    entry = add(paths)
    follower = add(paths, "Collars Revisited: A Follow Up Study", kind="reference", ids=Ids(doi="10.1/follow"))
    transport = use(plenty())
    target(transport)
    serve(transport, cites_url(TARGET_W, 10), listing(oa("W7", "Collars Revisited", doi="10.1/follow", year=2025),
                                                     oa("W8", "Herds From Space", year=2026), count=42))
    code, out = cli("graph", "cited-by", entry.id, "-k", "10")
    assert code == 0, out
    data = out["data"]
    assert data["total"] == 42 and data["count"] == 2 and data["work"] == TARGET_W
    assert [r["in_library"] for r in data["results"]] == [follower.slug, None]
    assert data["results"][1] == {"ids": {"openalex": "W8"}, "title": "Herds From Space", "year": 2026,
                                  "first_author": "Jane Doe", "in_library": None}
    assert not _refs_file(paths, entry).exists()


def test_cited_by_with_the_budget_spent_is_deferred(cli, paths, use):
    entry = add(paths)
    target(use(budget_spent()))
    code, out = cli("graph", "cited-by", entry.id)
    assert code == 0 and out["data"]["results"] == [] and out["data"]["deferred"]


def test_k_is_kept_within_what_openalex_serves(cli, paths, use):
    entry = add(paths)
    transport = use(plenty())
    target(transport)
    serve(transport, cites_url(TARGET_W, 200), listing())
    code, out = cli("graph", "cited-by", entry.id, "-k", "5000")
    assert code == 0 and cites_url(TARGET_W, 200) in urls(transport)
