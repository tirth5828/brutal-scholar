"""The resolver chain and the privacy gate, on recorded answers."""
import json
import urllib.error
import urllib.parse

import pytest
from conftest import FIXTURES, CountingTransport, FakeOpener, NothingThereTransport

from brutal_scholar.config import Config
from brutal_scholar.fsutil import read_json, read_jsonl
from brutal_scholar.http import HttpTransport, may_lookup, may_search_title
from brutal_scholar.localbib import LocalBib
from brutal_scholar.model import Author, Entry, Ids, OpenAccess, Probe, Resolved
from brutal_scholar.resolve import (apply_resolved, authors_overlap, default_sources, family_name, match_title,
                                    norm_title, resolve, resolve_probe, title_score)
from brutal_scholar.sources import Sources, Work
from brutal_scholar.sources import arxiv as arxiv_mod
from brutal_scholar.sources import openalex as openalex_mod
from brutal_scholar.sources.openalex import parse_work

CFG = Config()
ATTENTION = "Attention Is All You Need"
BERT = "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
ZEBRA = "Tracking Zebra Migration with Satellite Collars and Bakery Sourdough Starters"
EMPTY_FEED = "<?xml version='1.0' encoding='UTF-8'?><feed xmlns=\"http://www.w3.org/2005/Atom\"></feed>"   # hand-written


def oa_doi(doi):
    return f"{openalex_mod.BASE}/works/doi:{doi}?select={openalex_mod.SELECT}"


def oa_search(title):
    words = urllib.parse.quote(openalex_mod.query_words(title), safe="")
    return f"{openalex_mod.BASE}/works?search={words}&per_page=5&select={openalex_mod.SELECT}"


def arxiv_title(title):
    q = urllib.parse.quote(f'ti:"{arxiv_mod.query_words(title)}"', safe=":")
    return f"{arxiv_mod.API}?search_query={q}&max_results=5"


def hosts(replay):
    return [urllib.parse.urlsplit(r["url"]).hostname for r in replay.requests]


def fixture_works(name_part):
    """The OpenAlex works in one recorded search answer."""
    path = next(p for p in FIXTURES.glob("openalex__*.json") if name_part in p.name)
    return [parse_work(w) for w in json.loads(read_json(path)["body"])["results"]]


# --------------------------------------------------------------------------- the chain: identifiers


def test_arxiv_id_path_merges_arxiv_and_openalex_with_provenance(sources, replay):
    entry = Entry(ids=Ids(arxiv="1706.03762"), title="Attention ls All You Need", title_source="pdf-largest-font")
    r = resolve(entry, sources=sources, config=CFG)
    assert r.state == "resolved"
    assert hosts(replay) == ["export.arxiv.org", "api.openalex.org"]        # one each; no search was spent
    assert "search=" not in replay.requests[1]["url"]
    assert r.title == ATTENTION and len(r.authors) == 8 and r.year == 2017
    assert r.abstract.startswith("The dominant sequence transduction models")
    assert r.venue == "neural information processing systems"
    assert r.ids.arxiv == "1706.03762" and r.ids.openalex == "W2626778328" and r.ids.doi is None
    assert r.oa == OpenAccess(is_oa=True, license=None, url="https://arxiv.org/pdf/1706.03762v7")
    assert r.authors[0] == Author(name="Ashish Vaswani", orcid="0000-0002-7794-2085", openalex="A5103024730")
    assert r.sources == {"title": "arxiv", "authors": "arxiv", "author_ids": "openalex", "venue": "openalex",
                         "year": "openalex", "abstract": "arxiv", "oa": "arxiv", "ids.arxiv": "arxiv",
                         "ids.openalex": "openalex"}


def test_arxiv_answer_alone_is_enough_when_openalex_is_down(replay):
    replay.add(oa_doi("10.48550/arxiv.1706.03762"), status=0, error="network: URLError: no route")
    r = resolve(Entry(ids=Ids(arxiv="1706.03762")), sources=Sources(replay), config=CFG)
    assert r.state == "resolved" and r.title == ATTENTION
    assert r.venue == "arXiv" and r.sources["venue"] == "arxiv" and r.year == 2017
    assert r.ids.openalex is None


def test_arxiv_journal_reference_and_doi_lead_to_the_doi_step(replay):
    """hep-th/9711200 carries a DOI: OpenAlex is asked for that DOI, then Crossref when it has nothing."""
    replay.add(oa_doi("10.1023/a:1026654312961".replace(":", "%3A")), status=404, body="{}")
    replay.add("https://api.crossref.org/works/10.1023%2Fa%3A1026654312961", status=404, body="Resource not found.")
    r = resolve(Entry(ids=Ids(arxiv="hep-th/9711200")), sources=Sources(replay), config=CFG)
    assert hosts(replay) == ["export.arxiv.org", "api.openalex.org", "api.crossref.org"]
    assert r.state == "resolved" and r.ids.doi == "10.1023/a:1026654312961" and r.ids.arxiv == "hep-th/9711200"
    assert r.venue == "Adv.Theor.Math.Phys.2:231-252,1998" and r.year == 1997


def test_doi_path_uses_openalex_and_does_not_ask_crossref(sources, replay):
    r = resolve(Entry(ids=Ids(doi="10.18653/v1/N19-1423")), sources=sources, config=CFG)
    assert r.state == "resolved" and hosts(replay) == ["api.openalex.org"]
    assert r.title == BERT and r.year == 2019 and "North American Chapter" in r.venue
    assert r.ids.doi == "10.18653/v1/n19-1423" and r.ids.acl == "n19-1423" and r.ids.openalex == "W2963341956"
    assert r.oa.license == "cc-by" and r.sources["oa"] == "openalex" and r.sources["ids.doi"] == "openalex"


def test_doi_path_falls_back_to_crossref_when_openalex_has_nothing(replay):
    replay.add(oa_doi("10.1038/nature14539"), status=404, body="{}")
    r = resolve(Entry(ids=Ids(doi="10.1038/nature14539")), sources=Sources(replay), config=CFG)
    assert r.state == "resolved" and hosts(replay) == ["api.openalex.org", "api.crossref.org"]
    assert (r.title, r.venue, r.year) == ("Deep learning", "Nature", 2015)
    assert r.sources["title"] == "crossref" and [a.name for a in r.authors][0] == "Yann LeCun"


def test_doi_path_crossref_answers_while_openalex_is_rate_limited(replay):
    replay.add(oa_doi("10.1038/nature14539"), status=429, headers={"Retry-After": "60"})
    r = resolve(Entry(ids=Ids(doi="10.1038/nature14539")), sources=Sources(replay), config=CFG)
    assert r.state == "resolved" and r.venue == "Nature"


def test_doi_path_is_deferred_when_openalex_cannot_answer_and_crossref_has_nothing(replay):
    replay.add(oa_doi("10.9999/no-such-doi-fixture-0001"), status=429)
    r = resolve(Entry(ids=Ids(doi="10.9999/no-such-doi-fixture-0001"), title=ATTENTION),
                sources=Sources(replay), config=CFG)
    assert r.state == "deferred" and "openalex: rate limited" in r.note
    assert len(replay.requests) == 2                              # no title search while an ID lookup waits


def test_an_id_no_source_knows_and_no_title_is_failed(sources, replay):
    r = resolve(Entry(ids=Ids(doi="10.9999/no-such-doi-fixture-0001")), sources=sources, config=CFG)
    assert r.state == "failed" and hosts(replay) == ["api.openalex.org", "api.crossref.org"]


def test_an_acl_id_is_tried_as_its_doi(sources, replay):
    r = resolve(Entry(ids=Ids(acl="N19-1423")), sources=sources, config=CFG)
    assert r.state == "resolved" and r.title == BERT and len(replay.requests) == 1


# --------------------------------------------------------------------------- the chain: title match


def test_title_match_accepts_the_work_whose_author_is_shared(sources, replay):
    entry = Entry(title=ATTENTION, authors=[Author("Vaswani, Ashish"), Author("N. Shazeer")])
    r = resolve(entry, sources=sources, config=CFG)
    assert r.state == "resolved" and hosts(replay) == ["api.openalex.org"]
    assert r.ids.openalex == "W2626778328" and r.ids.arxiv == "1706.03762" and r.year == 2017
    assert "matched by title (100) at openalex" in r.note


def test_title_match_rejects_same_title_by_other_people_at_both_sources(sources, replay):
    entry = Entry(title=ATTENTION, authors=[Author("Jane Doe")])
    r = resolve(entry, sources=sources, config=CFG)
    assert r.state == "failed" and hosts(replay) == ["api.openalex.org", "export.arxiv.org"]
    assert "authors are different people" in r.note and r.title is None


def test_title_match_uses_the_names_on_the_first_page_when_the_entry_has_no_authors(sources):
    """The recorded search holds two works titled "Attention Is All You Need": 2017 and a 2025 book chapter."""
    chapter = resolve(Entry(title=ATTENTION), sources=sources, config=CFG, hints=["J. Mark Bishop1, Goldsmiths"])
    assert chapter.state == "resolved" and chapter.year == 2025 and chapter.ids.doi == "10.1201/9781003561460-19"
    paper = resolve(Entry(title=ATTENTION), sources=sources, config=CFG,
                    hints=["Ashish Vaswani∗ Google Brain", "Noam Shazeer∗"])
    assert paper.ids.openalex == "W2626778328"
    nobody = resolve(Entry(title=ATTENTION), sources=sources, config=CFG, hints=["Jane Doe, Somewhere University"])
    assert nobody.state == "failed" and "none of its authors is named on the first page" in nobody.note


def test_title_match_with_no_author_at_all_takes_only_a_far_more_cited_work(sources):
    r = resolve(Entry(title=ATTENTION), sources=sources, config=CFG)
    assert r.state == "resolved" and r.ids.openalex == "W2626778328"
    assert "2 works share the title" in r.note


def test_title_nobody_has_is_failed_after_both_searches(replay):
    replay.add(arxiv_title(ZEBRA), body=EMPTY_FEED)
    r = resolve(Entry(title=ZEBRA), sources=Sources(replay), config=CFG)
    assert r.state == "failed" and hosts(replay) == ["api.openalex.org", "export.arxiv.org"]


def test_title_found_at_arxiv_when_openalex_has_no_match(replay):
    replay.add(oa_search(BERT), body='{"meta": {"count": 0}, "results": []}')          # hand-written: no hit
    replay.add(oa_doi("10.48550/arxiv.1810.04805"), status=0, error="network: TimeoutError: timed out")
    r = resolve(Entry(title=BERT, authors=[Author("Jacob Devlin")]), sources=Sources(replay), config=CFG)
    assert r.state == "resolved" and r.ids.arxiv == "1810.04805" and r.sources["title"] == "arxiv"
    assert "matched by title (100) at arxiv" in r.note
    assert hosts(replay) == ["api.openalex.org", "export.arxiv.org", "api.openalex.org"]


def test_match_title_scores_and_thresholds():
    works = fixture_works("search-attention")
    assert title_score(ATTENTION, "attention is all you need.") == 100
    assert title_score(ATTENTION, "Attention Is All You Need In Speech Separation") < 92
    assert title_score("Naïve Bayes: A Résumé", "Naive Bayes - a resume") == 100
    assert norm_title("  BERT:  Pre-training\nof Deep…") == "bert pre training of deep"
    who = [Author("Ashish Vaswani")]
    assert match_title("Atention Is All You Need", who, works)[0].ids.openalex == "W2626778328"       # a typo
    miss, why = match_title("Attention Is All You Need for Speech", who, works)
    assert miss is None and "no title is at least 92 alike" in why
    assert match_title(ATTENTION, who, [])[0] is None


def test_match_title_prefers_the_published_record_and_keeps_the_preprints_arxiv_id():
    works = fixture_works("filter-title-search-bert")          # the arXiv preprint, the NAACL paper, a commentary
    best, why = match_title(BERT, [Author("Jacob Devlin")], works)
    assert best.ids.doi == "10.18653/v1/n19-1423" and best.ids.arxiv == "1810.04805"
    assert works[1].ids.arxiv is None                           # the fixture record itself is not altered
    assert match_title(BERT, [], works)[0].ids.openalex == "W2963341956"   # one work in two records: no doubt


def test_match_title_refuses_when_it_cannot_tell_same_title_works_apart():
    a = Work(source="openalex", title="A Survey of Graph Neural Networks", authors=[Author("Ann Lee")],
             extra={"cited_by_count": 900})
    b = Work(source="openalex", title="A Survey of Graph Neural Networks", authors=[Author("Bo Chen")],
             extra={"cited_by_count": 400})
    none, why = match_title("A Survey of Graph Neural Networks", [], [a, b])
    assert none is None and "2 different works share this title" in why
    assert match_title("A Survey of Graph Neural Networks", [Author("B. Chen")], [a, b])[0] is b
    short = Work(source="openalex", title="Deep learning", authors=[Author("Yann LeCun")])
    assert match_title("Deep learning", [], [short])[0] is None
    assert match_title("Deep learning", [Author("LeCun, Yann")], [short])[0] is short


def test_family_names_and_overlap():
    assert family_name("Ashish Vaswani") == family_name("Vaswani, Ashish") == "vaswani"
    assert family_name("Martin Luther King Jr.") == "king" and family_name("Søren Kierkegård") == "kierkegard"
    assert authors_overlap([Author("Kaiming He")], [Author("He, Kaiming")]) is True
    assert authors_overlap([Author("Kaiming He")], [Author("He Kaiming")]) is True      # a source swapped the order
    assert authors_overlap([Author("Jane Doe")], [Author("John Roe")]) is False
    assert authors_overlap([], [Author("John Roe")]) is None


# --------------------------------------------------------------------------- states that send nothing


def test_spent_openalex_budget_defers_with_zero_requests():
    transport = CountingTransport(budget=0)
    r = resolve(Entry(title=ATTENTION, authors=[Author("Ashish Vaswani")]), sources=Sources(transport), config=CFG)
    assert r.state == "deferred" and "budget" in r.note
    assert transport.calls == []


@pytest.mark.parametrize("entry", [
    Entry(kind="draft", title="My Unpublished Idea About Zebras", ids=Ids(arxiv="1706.03762")),
    Entry(kind="own-paper", kind_confirmed=False, title="My Unpublished Idea About Zebras"),
    Entry(kind="reference", title=ATTENTION, merged_into="e-0000000001"),
])
def test_the_gate_skips_drafts_unconfirmed_own_papers_and_merged_entries_with_zero_requests(entry):
    transport = CountingTransport()
    r = resolve(entry, sources=Sources(transport), config=CFG)
    assert r.state == "skipped" and transport.calls == []


# The title gate (http.may_search_title): a title is sent only for a reference or a lead.

SECRET_TITLE = "My Unpublished Idea About Zebras and Sourdough"


def _title_left_the_machine(transport) -> bool:
    return any("Zebras" in u or "Unpublished" in u or "Sourdough" in u for u in transport.calls)


def test_unconfirmed_own_paper_with_an_arxiv_id_gets_the_id_lookup_but_no_title_search():
    transport = NothingThereTransport()                           # every source answers "not here"
    entry = Entry(kind="own-paper", kind_confirmed=False, title=SECRET_TITLE, ids=Ids(arxiv="2301.00001"),
                  authors=[Author("Ada Example")])
    r = resolve(entry, sources=Sources(transport), config=CFG)
    assert [urllib.parse.urlsplit(u).hostname for u in transport.lookups] == ["export.arxiv.org", "api.openalex.org"]
    assert transport.lookups[0].endswith("id_list=2301.00001")    # the ID lookup was made, and failed
    assert transport.searches == [] and not _title_left_the_machine(transport)
    assert r.state == "skipped" and "title is not sent" in r.note


@pytest.mark.parametrize("ids", [Ids(), Ids(doi="10.9999/no-such-doi-fixture-0001"), Ids(arxiv="2301.00001")])
def test_a_confirmed_own_paper_no_id_confirms_gets_no_title_search_either(ids):
    transport = NothingThereTransport()
    entry = Entry(kind="own-paper", kind_confirmed=True, title=SECRET_TITLE, ids=ids)
    r = resolve(entry, sources=Sources(transport), config=CFG)
    assert transport.searches == [] and not _title_left_the_machine(transport)
    assert r.state == "skipped"
    assert bool(transport.lookups) == (not ids.is_empty())


def test_a_draft_makes_zero_requests_with_or_without_an_id():
    transport = NothingThereTransport()
    for ids in (Ids(), Ids(arxiv="2301.00001"), Ids(doi="10.1/x")):
        r = resolve(Entry(kind="draft", title=SECRET_TITLE, ids=ids), sources=Sources(transport), config=CFG)
        assert r.state == "skipped"
    assert transport.calls == []


@pytest.mark.parametrize("kind", ["reference", "lead"])
def test_a_reference_or_lead_with_no_ids_does_run_the_title_search(kind):
    transport = NothingThereTransport()
    r = resolve(Entry(kind=kind, title=ATTENTION), sources=Sources(transport), config=CFG)
    assert len(transport.searches) == 2 and transport.lookups == []
    assert "search=Attention%20Is%20All%20You%20Need" in transport.searches[0]
    assert "search_query=ti:%22Attention%20Is%20All%20You%20Need%22" in transport.searches[1]
    assert r.state == "failed"


def test_a_reference_whose_id_no_source_knows_falls_back_to_the_title_search():
    transport = NothingThereTransport()
    resolve(Entry(kind="reference", title=ATTENTION, ids=Ids(arxiv="2301.00001")), sources=Sources(transport),
            config=CFG)
    assert len(transport.lookups) == 2 and len(transport.searches) == 2


def test_an_own_paper_confirmed_by_its_id_is_resolved_without_any_title_search(sources, replay):
    entry = Entry(kind="own-paper", kind_confirmed=False, title=ATTENTION, ids=Ids(arxiv="1706.03762"))
    r = resolve(entry, sources=sources, config=CFG)
    assert r.state == "resolved" and all("search" not in q["url"] for q in replay.requests)


def test_may_search_title_rules():
    for kind in ("reference", "lead"):
        assert may_search_title(Entry(kind=kind, title="x"), CFG)
    for confirmed in (False, True):
        own = Entry(kind="own-paper", kind_confirmed=confirmed, title="x", ids=Ids(arxiv="2301.00001"))
        assert not may_search_title(own, CFG)                               # nothing confirmed it as public
        assert may_search_title(own, CFG, confirmed_by_id=True)
    assert not may_search_title(Entry(kind="own-paper", kind_confirmed=False, title="x"), CFG, confirmed_by_id=True)
    assert not may_search_title(Entry(kind="draft", title="x", ids=Ids(doi="10.1/x")), CFG, confirmed_by_id=True)
    assert not may_search_title(Entry(kind="reference", title="x", merged_into="e-1"), CFG)
    assert not may_search_title(Entry(kind="reference", title="x"), Config(offline=True))


def test_an_unsure_or_personal_probe_is_never_looked_up():
    transport = CountingTransport()
    for verdict in ("unsure", "personal", "not-paper", "unreadable"):
        probe = Probe(path="C:/x/scan.pdf", sha1="0" * 40, size=1, mtime_ns=1, n_pages=3, verdict=verdict,
                      ids=Ids(doi="10.18653/v1/n19-1423"), title="Curriculum Vitae of A Person")
        assert may_lookup(probe, CFG) is False
        assert resolve_probe(probe, sources=Sources(transport), config=CFG).state == "skipped"
    assert transport.calls == []


def test_a_paper_probe_is_resolved_with_its_author_lines_and_never_as_a_draft(sources, replay):
    probe = Probe(path="C:/x/attention.pdf", sha1="1" * 40, size=1, mtime_ns=1, n_pages=15, verdict="paper",
                  title=ATTENTION, author_lines=["Ashish Vaswani∗", "Google Brain", "Noam Shazeer∗"])
    assert may_lookup(probe, CFG) is True
    r = resolve_probe(probe, sources=sources, config=CFG)
    assert r.state == "resolved" and r.ids.arxiv == "1706.03762"
    before = len(replay.requests)
    assert resolve_probe(probe, sources=sources, config=CFG, kind="draft").state == "skipped"
    assert len(replay.requests) == before


def test_config_offline_and_the_offline_flag_send_nothing():
    transport = CountingTransport()
    entry = Entry(ids=Ids(arxiv="1706.03762", doi="10.18653/v1/n19-1423"), title=ATTENTION)
    assert resolve(entry, sources=Sources(transport), config=Config(offline=True)).state == "deferred"
    assert resolve(entry, sources=Sources(transport), config=CFG, offline=True).state == "deferred"
    assert resolve(entry, sources=None, config=CFG).state == "deferred"
    assert transport.calls == []


def test_may_lookup_rules():
    assert may_lookup(Entry(kind="reference", title="x"), CFG)
    assert may_lookup(Entry(kind="lead", title="x"), CFG)
    assert not may_lookup(Entry(kind="draft", ids=Ids(doi="10.1/x")), CFG)
    assert not may_lookup(Entry(kind="own-paper", kind_confirmed=False), CFG)             # may be an unpublished draft
    assert may_lookup(Entry(kind="own-paper", kind_confirmed=False, ids=Ids(arxiv="1706.03762")), CFG)
    assert may_lookup(Entry(kind="own-paper", kind_confirmed=True), CFG)
    assert not may_lookup(Entry(kind="reference", merged_into="e-1"), CFG)
    assert not may_lookup(Entry(kind="reference"), Config(offline=True))


# --------------------------------------------------------------------------- network trouble


def test_network_error_from_the_transport_is_deferred_not_raised():
    transport = CountingTransport()                              # answers status 0, "network: ..."
    for entry in (Entry(ids=Ids(arxiv="1706.03762")), Entry(ids=Ids(doi="10.1038/nature14539")),
                  Entry(title=ATTENTION, authors=[Author("Ashish Vaswani")])):
        r = resolve(entry, sources=Sources(transport), config=CFG)
        assert r.state == "deferred" and "network down" in r.note
    assert transport.calls


def test_the_whole_stack_survives_a_dead_network_and_then_rests(paths, clock):
    opener = FakeOpener(urllib.error.URLError("[WinError 10051] network unreachable"))
    transport = HttpTransport(paths, config=CFG, clock=clock, sleep=clock.sleep, opener=opener)
    sources = Sources(transport)
    first = resolve(Entry(title=ATTENTION), sources=sources, config=CFG)
    assert first.state == "deferred" and len(opener.requests) == 3            # three attempts, then give up
    second = resolve(Entry(title=BERT), sources=sources, config=CFG)
    assert second.state == "deferred" and len(opener.requests) == 3           # the host rests: nothing sent
    assert [ln["status"] for ln in read_jsonl(paths.outbound_log)] == [0, 0, 0]


def test_through_the_real_transport_requests_are_logged_once_and_then_cached(paths, clock, replay):
    """The recorded bodies served through HttpTransport: pacing, log and cache under the resolver."""
    class FromFixtures(FakeOpener):
        def open(self, request, timeout=None):
            rec = replay.responses[request.full_url]
            self.answers = [(rec["status"], rec["headers"], rec["body"].encode("utf-8"))]
            return super().open(request, timeout)

    opener = FromFixtures()
    make = lambda: Sources(HttpTransport(paths, config=CFG, clock=clock, sleep=clock.sleep, opener=opener))  # noqa: E731
    entry = Entry(ids=Ids(arxiv="1706.03762"))
    assert resolve(entry, sources=make(), config=CFG).state == "resolved"
    lines = read_jsonl(paths.outbound_log)
    assert [ln["host"] for ln in lines] == ["export.arxiv.org", "api.openalex.org"]
    assert [ln["purpose"] for ln in lines] == ["arxiv: record by ID", "openalex: work by DOI"]
    again = resolve(entry, sources=make(), config=CFG)           # another run of the command
    assert again.state == "resolved" and again.title == ATTENTION
    assert len(opener.requests) == 2 and len(read_jsonl(paths.outbound_log)) == 2
    assert make().transport.budget_report()["remaining_usd"] == 0.1


def test_resolving_never_reads_a_planted_key_or_proxy(planted_env, sources, replay):
    resolve(Entry(ids=Ids(arxiv="1706.03762")), sources=sources, config=CFG)
    resolve(Entry(title=ATTENTION, authors=[Author("Ashish Vaswani")]), sources=sources, config=CFG)
    assert planted_env.touched == []
    assert all("planted" not in r["url"] for r in replay.requests)


def test_default_sources_is_anonymous_and_reads_no_environment(planted_env, paths):
    s = default_sources(paths, CFG)
    assert isinstance(s.transport, HttpTransport) and s.arxiv.transport is s.transport
    assert s.transport.user_agent.startswith("brutal-scholar/") and planted_env.touched == []


# --------------------------------------------------------------------------- local BibTeX in the chain


BIB = """@inproceedings{devlin-etal-2019-bert,
    title = "{BERT}: Pre-training of Deep Bidirectional Transformers for Language Understanding",
    author = "Devlin, Jacob and Chang, Ming-Wei and Lee, Kenton and Toutanova, Kristina",
    booktitle = "Proceedings of NAACL-HLT 2019",
    year = "2019",
    url = "https://aclanthology.org/N19-1423",
    doi = "10.18653/v1/N19-1423",
}
"""


def test_local_bibtex_alone_when_offline_and_as_the_base_when_online(tmp_path, sources, replay):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB, encoding="utf-8")
    cfg = Config(bib_files=[str(bib)])
    entry = Entry(ids=Ids(acl="N19-1423"), title="BERT Pre-training of Deep")
    local = resolve(entry, config=cfg, offline=True)
    assert local.state == "local" and local.title == BERT and local.venue == "Proceedings of NAACL-HLT 2019"
    assert local.sources["title"] == "local-bib" and replay.requests == []

    online = resolve(entry, sources=sources, config=cfg, localbib=LocalBib(cfg.bib_files))
    assert online.state == "resolved" and hosts(replay) == ["api.openalex.org"]
    assert online.sources["title"] == "local-bib" and online.sources["venue"] == "local-bib"   # the researcher's file wins
    assert online.venue == "Proceedings of NAACL-HLT 2019"
    assert online.sources["abstract"] == "openalex" and online.ids.openalex == "W2963341956"

    skipped = resolve(Entry(kind="draft", ids=Ids(acl="N19-1423")), sources=sources, config=cfg)
    assert skipped.state == "skipped" and skipped.title == BERT and len(replay.requests) == 1


# --------------------------------------------------------------------------- apply_resolved


def test_apply_resolved_records_where_each_field_came_from(sources):
    entry = Entry(ids=Ids(arxiv="1706.03762"), title="Attention ls All You Need", title_source="pdf-largest-font",
                  abstract="The dominant sequence trans- duction models", provenance={"title": "pdf-largest-font",
                                                                                     "abstract": "pypdf"})
    apply_resolved(entry, resolve(entry, sources=sources, config=CFG))
    assert entry.resolve_state == "resolved" and entry.title == ATTENTION and entry.title_source == "arxiv"
    assert entry.abstract.startswith("The dominant sequence transduction models")       # the PDF cut is replaced
    assert entry.provenance == {"title": "arxiv", "authors": "arxiv", "author_ids": "openalex",
                                "venue": "openalex", "year": "openalex", "abstract": "arxiv", "oa": "arxiv",
                                "ids.openalex": "openalex"}
    assert entry.ids.openalex == "W2626778328" and entry.oa.url.endswith("1706.03762v7")


def test_apply_resolved_keeps_what_the_researcher_set_and_never_downgrades():
    entry = Entry(title="My Own Wording", abstract="A source's abstract.", venue="NeurIPS", resolve_state="resolved",
                  ids=Ids(doi="10.1/Published"), provenance={"title": "user", "abstract": "openalex"})
    r = Resolved(state="deferred", title="Their Wording", abstract="Another abstract.", venue="NIPS", year=2017,
                 ids=Ids(doi="10.1/preprint", openalex="W1"), sources={"title": "crossref", "abstract": "crossref",
                                                                      "venue": "crossref", "year": "crossref"})
    apply_resolved(entry, r)
    assert entry.title == "My Own Wording" and entry.abstract == "A source's abstract."
    assert entry.provenance["title"] == "user" and entry.provenance["abstract"] == "openalex"
    assert entry.venue == "NIPS" and entry.year == 2017 and entry.provenance["venue"] == "crossref"
    assert entry.ids.doi == "10.1/published" and entry.ids.alt_dois == ["10.1/preprint"] and entry.ids.openalex == "W1"
    assert entry.resolve_state == "resolved"                     # a later deferral does not undo a resolution
    fresh = Entry(title="x")
    assert apply_resolved(fresh, Resolved(state="deferred")).resolve_state == "deferred"
    assert apply_resolved(Entry(resolve_state="deferred"), Resolved(state="local")).resolve_state == "deferred"
    assert apply_resolved(Entry(resolve_state="deferred"), Resolved(state="failed")).resolve_state == "failed"
