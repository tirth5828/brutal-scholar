"""venue accepted: dblp's papers for one edition, and --as-leads (offline, never an own paper)."""
import sys

from venuekit import FakeDblp

from brutal_scholar import venues
from brutal_scholar.model import Author, Entry, Ids
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


def test_accepted_asks_dblp_for_the_stream_ccfddl_names(cli, venue_env, dblp):
    code, out = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "5")
    assert code == 0
    d = out["data"]
    assert (d["key"], d["year"], d["stream"], d["count"]) == ("iclr", 2025, "conf/iclr", 5)
    assert dblp.calls == [("conf/iclr", 2025, 5)]
    p = d["papers"][0]
    assert p["title"].startswith("Synthetic Fixture Paper One") and p["authors"] == ["Ada Example", "Ben Sample"]
    assert p["ids"] == {"dblp": "conf/iclr/ExampleS25"}
    assert "dblp" in d["source"] and d["licence"].startswith("CC0")
    assert "leads" not in d
    cli("venue", "accepted", "neurips", "--year", "2025")
    cli("venue", "accepted", "kdd", "--year", "2025")
    assert [c[0] for c in dblp.calls[1:]] == ["conf/nips", "conf/kdd"]


def test_as_leads_adds_venue_tagged_leads_offline(cli, venue_env, dblp, data_dir):
    code, out = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "4", "--as-leads", "--no-index")
    assert code == 0
    leads = out["data"]["leads"]
    assert len(leads["added"]) == 4 and leads["already_in_library"] == []
    assert leads["tag"] == "venue:iclr-2025" and leads["search_venue"] == "ICLR"
    assert [r["url"] for r in venue_env.requests] == [venues.CONF_URL, venues.ACC_URL]   # ccfddl only, no lookups
    store = Store(DataPaths(data_dir))
    entries = list(store.iter_entries())
    assert len(entries) == 4
    for e in entries:
        assert e.kind == "lead" and e.kind_confirmed and e.venue == "ICLR" and e.year == 2025
        assert "venue:iclr-2025" in e.body
        assert e.ids.dblp.startswith("conf/iclr/") and e.provenance["title"] == "dblp"
        assert e.resolve_state == "deferred"          # `resolve --pending` may add abstracts later
        assert e.touched == ""                        # a lead the researcher has not used yet


def test_as_leads_skips_papers_the_library_already_has(cli, venue_env, dblp, data_dir):
    store = Store(DataPaths(data_dir))
    mine = store.create(Entry(kind="own-paper", kind_confirmed=True, title=dblp.papers[1]["title"],
                              authors=[Author(name="Cleo Placeholder")], year=2025))
    ref = store.create(Entry(kind="reference", ids=Ids(dblp="conf/iclr/Fake25"), title="Probing linear structure"))
    _, out = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "4", "--as-leads", "--no-index")
    leads = out["data"]["leads"]
    assert {a["id"] for a in leads["already_in_library"]} == {mine.id, ref.id}
    assert len(leads["added"]) == 2
    store = Store(DataPaths(data_dir))
    assert store.get(mine.id).kind == "own-paper" and store.get(ref.id).kind == "reference"   # left alone
    _, again = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "4", "--as-leads", "--no-index")
    assert again["data"]["leads"]["added"] == [] and len(again["data"]["leads"]["already_in_library"]) == 4


def test_as_leads_syncs_the_index_so_search_by_venue_finds_them(cli, venue_env, dblp, data_dir):
    code, out = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "3", "--as-leads")
    assert code == 0 and "index" in out["data"]["leads"]
    code, found = cli("search", "sparse attention long contexts", "--venue", "ICLR", "-k", "3")
    assert code == 0 and found["data"]["hits"]
    assert all(h["venue"] == "ICLR" and h["kind"] == "lead" for h in found["data"]["hits"])


def test_an_edition_dblp_has_not_indexed_yet_says_so(cli, venue_env, monkeypatch):
    monkeypatch.setattr(venues, "dblp_client", lambda transport: FakeDblp(papers=[]))
    code, out = cli("venue", "accepted", "icml", "--year", "2026", "--as-leads")
    assert code == 0 and out["data"]["papers"] == [] and "leads" not in out["data"]
    assert "dblp lists no 2026 papers" in out["data"]["note"] and "--year 2025" in out["data"]["note"]


def test_dblp_failing_is_a_clean_error(cli, venue_env, monkeypatch):
    monkeypatch.setattr(venues, "dblp_client", lambda transport: FakeDblp(error=TimeoutError("slow")))
    code, out = cli("venue", "accepted", "iclr", "--year", "2025")
    assert code == 1 and out["error"]["code"] == "DBLP_UNAVAILABLE" and out["error"]["fix"]


def test_without_a_dblp_client_the_error_says_how_to_fix_it(cli, venue_env, monkeypatch):
    monkeypatch.setitem(sys.modules, "brutal_scholar.sources.dblp", None)     # makes the import fail
    code, out = cli("venue", "accepted", "iclr", "--year", "2025")
    assert code == 1 and out["error"]["code"] == "DBLP_MISSING"
    assert "setup" in out["error"]["fix"]


def test_k_and_year_are_checked(cli, venue_env, dblp):
    assert cli("venue", "accepted", "iclr", "--year", "2025", "-k", "0")[0] == 2
    assert cli("venue", "accepted", "iclr", "--year", "25")[0] == 2
    assert dblp.calls == []


def test_a_lookup_shaped_answer_is_accepted_too(vpaths):
    """If the dblp client answers with a Lookup (status, works) instead of a list, it still works."""
    from brutal_scholar.sources import Lookup
    papers = FakeDblp().by_venue_year("conf/iclr", 2025, 2)

    class LookupClient:
        def by_venue_year(self, stream_key, year, limit):
            return Lookup("ok", works=papers, source="dblp")

    class DeferredClient:
        def by_venue_year(self, stream_key, year, limit):
            return Lookup("deferred", reason="rate limited", source="dblp")

    out, works, warnings = venues.accepted("iclr", 2025, 5, LookupClient(), stream="conf/iclr")
    assert out["count"] == 2 and warnings == []
    out, works, warnings = venues.accepted("iclr", 2025, 5, DeferredClient(), stream="conf/iclr")
    assert works == [] and "rate limited" in warnings[0] and "note" not in out
