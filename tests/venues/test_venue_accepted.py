"""venue accepted: dblp's papers for one edition, and --as-leads (offline, never an own paper)."""
import sys

from venuekit import FakeDblp

from brutal_scholar import venues
from brutal_scholar.model import Author, Entry, Ids
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store


def test_accepted_asks_dblp_for_the_stream_ccfddl_names(cli, venue_env, dblp):
    code, out = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "6")
    assert code == 0
    d = out["data"]
    assert (d["key"], d["year"], d["stream"], d["count"]) == ("iclr", 2025, "conf/iclr", 6)
    assert dblp.calls == [("conf/iclr", 2025, venues.ACCEPTED_FETCH)]      # dblp's most; -k picks from them
    p = next(x for x in d["papers"] if x["title"].startswith("Synthetic Fixture Paper One"))
    assert p["authors"] == ["Ada Example", "Ben Sample"]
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


def test_a_lead_keeps_the_abstract_when_its_source_had_one(vpaths):
    """dblp gives no abstracts, so `entry show` of a lead says abstract: null. A source that has one keeps it."""
    from brutal_scholar.sources import Work
    with_abstract = Work(source="openalex", title="A Paper With An Abstract", authors=[Author(name="Ada Example")],
                         year=2025, abstract="We show a thing.\u200b  Twice.",
                         ids=Ids(dblp="conf/iclr/AbstractA25"))
    without = Work(source="dblp", title="A Paper Without One", authors=[Author(name="Ben Sample")], year=2025,
                   ids=Ids(dblp="conf/iclr/NoAbstractB25"))
    out = venues.add_leads(vpaths, [with_abstract, without], key="iclr", year=2025, venue_label="ICLR",
                           stream="conf/iclr")
    assert len(out["added"]) == 2
    store = Store(vpaths)
    by_title = {e.title: e for e in store.iter_entries()}
    kept = by_title["A Paper With An Abstract"]
    assert kept.abstract == "We show a thing. Twice."                     # cleaned like every source text
    assert kept.provenance["abstract"] == "openalex"
    assert by_title["A Paper Without One"].abstract is None
    assert "abstract" not in by_title["A Paper Without One"].provenance


def test_as_leads_skips_papers_the_library_already_has(cli, venue_env, dblp, data_dir):
    store = Store(DataPaths(data_dir))
    mine = store.create(Entry(kind="own-paper", kind_confirmed=True, title=dblp.papers[1]["title"],
                              authors=[Author(name="Cleo Placeholder")], year=2025))
    ref = store.create(Entry(kind="reference", ids=Ids(dblp="conf/iclr/Fake25"), title="Probing linear structure"))
    _, out = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "6", "--as-leads", "--no-index")
    leads = out["data"]["leads"]
    assert {a["id"] for a in leads["already_in_library"]} == {mine.id, ref.id}
    assert len(leads["added"]) == 4
    store = Store(DataPaths(data_dir))
    assert store.get(mine.id).kind == "own-paper" and store.get(ref.id).kind == "reference"   # left alone
    _, again = cli("venue", "accepted", "iclr", "--year", "2025", "-k", "6", "--as-leads", "--no-index")
    assert again["data"]["leads"]["added"] == [] and len(again["data"]["leads"]["already_in_library"]) == 6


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


# --------------------------------------------------------------------------- the main track, spread or near a topic


def _mixed(monkeypatch):
    import json
    from venuekit import MIXED_FIXTURE
    fake = FakeDblp(papers=json.loads(MIXED_FIXTURE.read_text(encoding="utf-8")))
    monkeypatch.setattr(venues, "dblp_client", lambda transport: fake)
    return fake


MAIN = {f"Synthetic Main {n}" for n in ("One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight")}


def _short(papers):
    return [p["title"].split(":")[0] for p in papers]


def test_accepted_keeps_the_main_conference_and_spreads_it_by_a_stable_hash(cli, venue_env, monkeypatch):
    fake = _mixed(monkeypatch)
    code, out = cli("venue", "accepted", "acl", "--year", "2024", "-k", "5")
    assert code == 0, out
    d = out["data"]
    assert fake.calls == [("conf/acl", 2024, venues.ACCEPTED_FETCH)]
    assert set(_short(d["papers"])) <= MAIN and d["count"] == 5
    assert d["fetched"] == 14 and d["main_track_only"] is True
    assert d["other_tracks_dropped"] == {"findings": 2, "demos": 1, "industry": 1, "student": 1, "workshop": 1}
    titles = [p["title"] for p in d["papers"]]
    assert titles != sorted(titles)                                   # not dblp's alphabetical first five
    _, again = cli("venue", "accepted", "acl", "--year", "2024", "-k", "5")
    assert [p["title"] for p in again["data"]["papers"]] == titles    # the same spread every time
    _, all_eight = cli("venue", "accepted", "acl", "--year", "2024", "-k", "30")
    assert set(_short(all_eight["data"]["papers"])) == MAIN


def test_all_tracks_keeps_findings_demos_industry_student_and_workshop_papers(cli, venue_env, monkeypatch):
    _mixed(monkeypatch)
    code, out = cli("venue", "accepted", "acl", "--year", "2024", "-k", "30", "--all-tracks")
    assert code == 0 and out["data"]["count"] == 14 and out["data"]["other_tracks_dropped"] == {}
    assert out["data"]["main_track_only"] is False


def test_topic_puts_the_papers_nearest_the_drafts_topic_first_and_is_never_sent(cli, venue_env, monkeypatch):
    fake = _mixed(monkeypatch)
    code, out = cli("venue", "accepted", "acl", "--year", "2024", "-k", "3", "--topic",
                    "faithfulness of retrieval-augmented generation")
    assert code == 0, out
    d = out["data"]
    assert _short(d["papers"])[:2] == ["Synthetic Main One", "Synthetic Main Six"]
    assert [p["topic_overlap"] for p in d["papers"]] == [4, 2, 0]    # the third shares none: the skill says so
    assert d["topic_words"] == ["faithfulness", "retrieval", "augmented", "generation"] and d["on_topic"] == 2
    assert all("Findings" not in p["title"] for p in d["papers"])    # the track filter still applies
    assert fake.calls == [("conf/acl", 2024, venues.ACCEPTED_FETCH)]  # dblp got the stream and year, nothing else
    assert not any("faithfulness" in r["url"].lower() for r in venue_env.requests)


def test_the_real_dblp_client_is_asked_for_200_records_and_its_tracks_are_filtered(vpaths):
    """The dblp client over a recorded-shape SPARQL answer: the query asks for ACCEPTED_FETCH rows."""
    import json
    from brutal_scholar.http import ReplayTransport
    from brutal_scholar.sources.dblp import DblpClient, query_url, venue_year_query

    def row(key, title, venue, ee):
        return {"p": {"value": f"https://dblp.org/rec/conf/acl/{key}"}, "t": {"value": title + "."},
                "y": {"value": "2024"}, "v": {"value": venue}, "e": {"value": ee},
                "names": {"value": "1=Ada Example"}}
    replay = ReplayTransport()
    replay.add(query_url(venue_year_query("conf/acl", 2024, venues.ACCEPTED_FETCH)), body=json.dumps(
        {"results": {"bindings": [row("A24", "A Main Paper", "ACL (1)", "https://aclanthology.org/2024.acl-long.9"),
                                  row("B24", "A Findings Paper", "ACL (Findings)", "https://aclanthology.org/x"),
                                  row("C24", "A Second Main Paper", "ACL (2)", "https://aclanthology.org/y")]}}),
        headers={"Content-Type": "application/sparql-results+json"})
    out, works, _ = venues.accepted("acl", 2024, 10, DblpClient(replay), stream="conf/acl")
    assert sorted(p["title"] for p in out["papers"]) == ["A Main Paper", "A Second Main Paper"]
    assert out["other_tracks_dropped"] == {"findings": 1} and len(replay.requests) == 1


def test_an_edition_with_only_side_track_records_says_how_to_see_them(vpaths):
    papers = FakeDblp(papers=[{"title": "Only Findings", "authors": ["A B"], "year": 2024, "venue": "ACL (Findings)",
                               "ids": {"dblp": "conf/acl/B24"}}])
    out, works, _ = venues.accepted("acl", 2024, 5, papers, stream="conf/acl")
    assert works == [] and "--all-tracks" in out["note"]


def test_venue_intel_asks_for_a_spread_and_for_papers_near_the_drafts_topic():
    from pathlib import Path
    body = (Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "venue-intel"
            / "SKILL.md").read_text(encoding="utf-8")
    spread = "brutal-scholar venue accepted <key> --year <year - 1> -k 30 --as-leads --json"
    topic = 'brutal-scholar venue accepted <key> --year <year - 1> -k 3 --topic "<the draft\'s key terms>" --as-leads --json'
    assert spread in body and topic in body and body.index(spread) < body.index(topic)
    assert "`topic_overlap`" in body and "main-conference" in body and "--all-tracks" in body
    assert "never a sentence from it" in body and "`NO_PDF_LINK`" in body
