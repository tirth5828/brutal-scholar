"""`sources search`: merging, deferral (Review Focus 2) and the privacy limits (Review Focus 3)."""
import io

import pytest
from disckit import FAILURES, FALLBACK, NO_HIT, NO_HIT_ANY, NO_HIT_FIRST, TOPIC, add_entry, lookup, replay, work
from disckit import no_transport, paths, use  # noqa: F401  (fixtures)

from brutal_scholar import discover
from brutal_scholar.http import HttpResponse, ReplayTransport
from brutal_scholar.model import OpenAccess

THREE = ("--source", "openalex", "--source", "arxiv", "--source", "crossref")


class Down(ReplayTransport):
    """Every source unreachable: the network is down."""

    def get(self, url, *, accept="application/json", purpose=""):
        self.requests.append({"url": url, "accept": accept, "purpose": purpose})
        return HttpResponse(url=url, accept=accept, error="network: URLError: down")


# --------------------------------------------------------------------------- merging


def test_records_merge_by_doi_then_arxiv_then_title():
    groups = discover.group_works([
        lookup("openalex", work("openalex", "Deep Learning", doi="10.1038/NATURE14539", year=2015),
               work("openalex", "Graph Attention Networks Revisited Again", arxiv="1710.10903", year=2018),
               work("openalex", "A Study of Sparse Mixture of Experts Routing", year=2023)),
        lookup("crossref", work("crossref", "Deep learning.", doi="https://doi.org/10.1038/nature14539", year=2015)),
        lookup("arxiv", work("arxiv", "Graph attention networks revisited again", arxiv="arXiv:1710.10903v3", year=2017),
               work("arxiv", "A study of sparse mixture-of-experts routing!", year=2022)),
    ])
    assert [sorted(w.source for w in g) for g in groups] == [
        ["crossref", "openalex"], ["arxiv", "openalex"], ["arxiv", "openalex"]]


def test_a_shared_title_far_apart_in_time_or_too_short_stays_two_works():
    groups = discover.group_works([
        lookup("openalex", work("openalex", "Learning to Rank Documents Quickly", year=2005),
               work("openalex", "BERT", year=2019)),
        lookup("arxiv", work("arxiv", "Learning to rank documents quickly", year=2021),
               work("arxiv", "BERT", year=2019)),
    ])
    assert len(groups) == 4


def test_a_third_record_can_join_two_groups_into_one():
    groups = discover.group_works([
        lookup("openalex", work("openalex", "One Paper About Sparse Attention Kernels", doi="10.1/a", year=2020)),
        lookup("arxiv", work("arxiv", "A different title entirely here", arxiv="2001.00001", year=2020)),
        lookup("crossref", work("crossref", "One paper about sparse attention kernels", arxiv="2001.00001", year=2020)),
    ])
    assert len(groups) == 1 and len(groups[0]) == 3


def test_the_merged_record_takes_each_field_from_the_source_trusted_for_it():
    oa = work("openalex", "Attention Is All You Need", doi="10.5555/3295222", year=2017, venue="NeurIPS",
              authors=("Ashish Vaswani", "Noam Shazeer"), abstract="short",
              oa=OpenAccess(is_oa=True, license="cc-by", url="https://x/landing"),
              extra={"cited_by_count": 9, "license": "cc-by", "pdf_url": None})
    ax = work("arxiv", "Attention Is All You Need", arxiv="1706.03762", year=2017, abstract="The arXiv abstract.",
              oa=OpenAccess(is_oa=True, url="https://arxiv.org/pdf/1706.03762v7"), venue=None)
    record = discover.merge([lookup("openalex", oa), lookup("arxiv", ax)])[0]
    assert record["sources"] == ["openalex", "arxiv"] and record["rank"] == 1
    assert record["ids"] == {"doi": "10.5555/3295222", "arxiv": "1706.03762"}
    assert record["abstract"] == "The arXiv abstract." and record["venue"] == "NeurIPS" and record["year"] == 2017
    assert record["pdf_url"] == "https://arxiv.org/pdf/1706.03762v7" and record["oa"] is True
    assert record["licence"] == "cc-by" and record["cited_by"] == 9 and record["in_library"] is None


PREPRINT = dict(arxiv="2303.02011", authors=("Ada Example",))
PUBLISHED_DOI = "10.1287/opre.2023.0217"


def _venue_year(*works):
    record = discover.combine(list(works))
    return record["venue"], record["year"], record["ids"].get("doi"), record["ids"].get("arxiv")


@pytest.mark.parametrize("published", [
    work("openalex", "Fair Ranking", doi=PUBLISHED_DOI, venue="Operations Research", year=2025, **PREPRINT),
    work("crossref", "Fair Ranking", doi=PUBLISHED_DOI, venue="Operations Research", year=2025),
])
def test_venue_and_year_come_from_the_published_versions_record_in_any_order(published):
    """The dry run of 2026-12-14 gave one work two years and venues. The published version's
    DOI-registered record (OpenAlex or Crossref) gives the venue and the year together; arXiv gives
    the preprint's own ID. The order the records arrive in changes nothing."""
    preprint = work("arxiv", "Fair Ranking", year=2023, **PREPRINT)
    want = ("Operations Research", 2025, PUBLISHED_DOI, "2303.02011")
    assert _venue_year(preprint, published) == want == _venue_year(published, preprint)


def test_the_published_year_wins_even_when_its_record_names_no_venue():
    preprint = work("arxiv", "Fair Ranking", year=2023, **PREPRINT)
    published = work("openalex", "Fair Ranking", doi=PUBLISHED_DOI, venue=None, year=2025, **PREPRINT)
    assert _venue_year(preprint, published)[:2] == (None, 2025) == _venue_year(published, preprint)[:2]


def test_an_openalex_record_of_the_preprint_yields_to_crossrefs_published_record():
    oa_preprint = work("openalex", "Fair Ranking", doi="10.48550/arxiv.2303.02011", venue="arXiv (Cornell University)",
                       year=2023)
    published = work("crossref", "Fair Ranking", doi=PUBLISHED_DOI, venue="Operations Research", year=2025)
    assert _venue_year(oa_preprint, published)[:2] == ("Operations Research", 2025)


def test_a_preprint_alone_is_named_as_the_preprint():
    """arXiv's own record: venue arXiv and the year of its first version. Its free-text journal
    reference is the authors' note, not DOI-registered metadata, so it never pairs with that year."""
    preprint = work("arxiv", "Large N", arxiv="hep-th/9711200", year=1997, venue="Adv.Theor.Math.Phys.2:231-252,1998")
    assert _venue_year(preprint)[:2] == ("arXiv", 1997)


def test_text_from_a_source_is_cleaned_before_it_leaves():
    w = work("crossref", "Title​ with‮ hidden\x07 marks", doi="10.1/z", abstract="A" * 5000)
    record = discover.merge([lookup("crossref", w)])[0]
    assert record["title"] == "Title with hidden marks" and len(record["abstract"]) <= discover.ABSTRACT_MAX


# --------------------------------------------------------------------------- search, through the command


def test_search_merges_the_sources_and_lists_what_was_searched(cli, use):
    transport = use(replay())
    code, out = cli("sources", "search", TOPIC, "-k", "5", *THREE, "--purpose", "idea-0007")
    assert code == 0 and out["ok"], out
    data = out["data"]
    assert data["query"] == TOPIC and data["deferred"] == []
    assert [(s["source"], s["status"], s["count"]) for s in data["searched"]] == [
        ("openalex", "ok", 5), ("arxiv", "ok", 5), ("crossref", "ok", 5)]
    assert len(data["results"]) == 12                          # 15 records, three of them the same work twice
    ragas = next(r for r in data["results"] if r["title"].startswith("Ragas"))
    assert ragas["sources"] == ["openalex", "arxiv"] and ragas["ids"]["arxiv"] == "2309.15217"
    for r in data["results"]:
        assert set(r) >= {"source", "title", "authors", "year", "venue", "ids", "abstract", "oa_url", "in_library"}
    assert all(req["purpose"].startswith("idea-0007 | ") for req in transport.requests)
    assert out["content_notice"]


def test_the_arxiv_line_of_searched_names_the_query_sent(cli, use):
    transport = use(replay())
    code, out = cli("sources", "search", TOPIC, "-k", "5", "--source", "arxiv")
    assert code == 0 and out["data"]["searched"] == [
        {"source": "arxiv", "status": "ok", "count": 5,
         "query": "all:retrieval AND all:augmented AND all:generation"}]
    assert len(transport.requests) == 1


def test_an_arxiv_query_with_no_hits_falls_back_once_and_says_so(cli, use):
    transport = use(replay(extra=(FALLBACK,)))
    code, out = cli("sources", "search", NO_HIT, "-k", "5", "--year", "2020-2025", "--source", "arxiv",
                    "--purpose", "idea-0002")
    assert code == 0 and out["ok"], out
    data = out["data"]
    assert data["searched"] == [{"source": "arxiv", "status": "ok", "count": 5, "query": NO_HIT_ANY,
                                 "step": f"fallback after no hits for: {NO_HIT_FIRST}"}]
    assert data["query"] == NO_HIT and len(data["results"]) == 5 and data["deferred"] == []
    assert [r["purpose"] for r in transport.requests] == ["idea-0002 | arxiv: topic search",
                                                          "idea-0002 | arxiv: topic search, fallback"]


def test_dblp_is_asked_only_when_named(cli, use):
    transport = use(replay())
    cli("sources", "search", TOPIC, "-k", "5", *THREE)
    assert not any("dblp" in r["url"] for r in transport.requests)
    code, out = cli("sources", "search", "graph neural network oversmoothing", "-k", "5", "--source", "dblp")
    assert code == 0 and out["data"]["searched"] == [{"source": "dblp", "status": "ok", "count": 5}]


def test_an_openalex_budget_of_zero_is_a_deferral_and_exit_0(cli, use):
    """Review Focus 2: the day's OpenAlex budget is spent mid-run."""
    transport = use(replay(budget=0))
    code, out = cli("sources", "search", TOPIC, "-k", "5", *THREE)
    assert code == 0 and out["ok"]
    data = out["data"]
    assert data["deferred"] == [{"source": "openalex", "reason": "budget spent for today"}]
    assert data["searched"][0] == {"source": "openalex", "status": "deferred", "count": 0,
                                   "reason": "budget spent for today"}
    assert len(data["results"]) == 8 and all("openalex" not in r["sources"] for r in data["results"])
    assert not any("api.openalex.org" in r["url"] for r in transport.requests)    # no request was spent on it
    assert any("Deferred for now: openalex" in w for w in out["warnings"])


def test_searches_during_an_openalex_outage_are_deferred_at_once_with_the_reason(cli, use, paths):
    """The dry run of 2026-12-14: OpenAlex answered 503 and 504 for 14 minutes. The first search pays one
    quick retry; the searches after it, each a separate command, defer OpenAlex without a request or a wait."""
    import json as _json
    from sources.srckit import FakeClock, FakeOpener          # the transport tests' fakes: no socket
    from brutal_scholar.http import HttpTransport
    clock = FakeClock()
    crossref = (200, {"Content-Type": "application/json"}, _json.dumps({"message": {"items": []}}).encode())

    class ByHost(FakeOpener):
        def open(self, request, timeout=None):
            self.answers = [(503, {}, b"down")] if "openalex" in request.full_url else [crossref]
            return super().open(request, timeout)

    opener = ByHost()
    use(HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=opener))
    pair = ("--source", "openalex", "--source", "crossref")
    code, out = cli("sources", "search", "faithfulness monitoring decoding", *pair)
    assert code == 0 and out["data"]["deferred"] == [{"source": "openalex", "reason": "source error (HTTP 503)"}]
    assert clock.slept == [pytest.approx(3.0)]
    sent = len(opener.requests)
    for query in ("hybrid retrieval score fusion", "retrieval score features hallucination"):
        clock.now += 60
        code, out = cli("sources", "search", query, *pair)
        assert code == 0 and out["data"]["searched"][1]["source"] == "crossref"
        (deferred,) = out["data"]["deferred"]
        assert deferred["source"] == "openalex" and deferred["reason"].startswith("source resting (server error, ")
        assert any("Deferred for now: openalex" in w for w in out["warnings"])
    assert len(opener.requests) == sent + 2                     # Crossref only
    assert clock.slept == [pytest.approx(3.0)]                   # and nothing waited


def test_sources_search_does_not_say_when_an_answer_was_cached(cli, use, paths):
    """lit-review counts its `sources search` calls; whether a cached answer counts follows from this:
    the same search sent, then answered from the cache, gives the same output."""
    import json
    from sources.srckit import FakeClock, FakeOpener
    from brutal_scholar.http import HttpTransport
    body = json.dumps({"meta": {"count": 1}, "results": [{"id": "https://openalex.org/W1", "title": "A Paper",
                                                          "publication_year": 2024}]}).encode()
    opener, clock = FakeOpener((200, {"Content-Type": "application/json"}, body)), FakeClock()
    use(HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=opener))
    sent = cli("sources", "search", "retrieval augmented generation", "--source", "openalex")
    cached = cli("sources", "search", "retrieval augmented generation", "--source", "openalex")
    assert len(opener.requests) == 1 and sent[0] == cached[0] == 0
    assert sent[1]["data"] == cached[1]["data"] and sent[1]["data"]["results"]
    assert "cache" not in json.dumps(cached[1]).lower()


def test_a_live_429_from_core_is_a_deferral_and_the_rest_still_answer(cli, use):
    transport = replay()
    transport.responses.update(ReplayTransport(FAILURES).responses)
    use(transport)
    code, out = cli("sources", "search", TOPIC, "-k", "5")          # the default four sources
    assert code == 0
    assert out["data"]["deferred"] == [{"source": "core", "reason": "rate limited"}]
    assert {s["source"] for s in out["data"]["searched"] if s["status"] == "ok"} == {"openalex", "arxiv", "crossref"}


def test_the_network_down_everywhere_still_exits_0_with_every_source_deferred(cli, use):
    use(Down())
    code, out = cli("sources", "search", TOPIC)
    assert code == 0 and out["data"]["results"] == []
    assert [d["source"] for d in out["data"]["deferred"]] == ["openalex", "arxiv", "crossref", "core"]
    assert {d["reason"] for d in out["data"]["deferred"]} == {"network down"}


def test_an_unexpected_body_is_a_deferral_not_a_traceback(cli, use):
    class Garbage(ReplayTransport):
        def get(self, url, *, accept="application/json", purpose=""):
            return HttpResponse(status=200, headers={"Content-Type": accept}, body=b"[1, 2", url=url, accept=accept)
    use(Garbage())
    code, out = cli("sources", "search", TOPIC, "--source", "openalex", "--source", "core")
    assert code == 0 and {d["source"] for d in out["data"]["deferred"]} == {"openalex", "core"}


# --------------------------------------------------------------------------- what may leave the machine


def test_a_query_over_300_characters_is_a_usage_error_and_nothing_is_built(cli, no_transport):
    """Review Focus 3: a draft paragraph pasted as a query never leaves."""
    paragraph = ("We propose a method that " * 13)[:301]
    assert len(paragraph) == 301
    code, out = cli("sources", "search", paragraph)
    assert code == 2 and out["error"]["code"] == "USAGE"
    assert "300" in out["error"]["message"] and "keywords" in out["error"]["fix"]
    code, out = cli("sources", "search", paragraph, "--embargo")
    assert code == 2


def test_a_long_query_on_stdin_is_refused_too(cli, no_transport, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("seed text of an idea " * 20))
    code, out = cli("sources", "search", "-")
    assert code == 2 and "keywords" in out["error"]["fix"]


def test_300_characters_is_still_allowed():
    assert len(discover.check_query("x" * 300)) == 300
    with pytest.raises(Exception):
        discover.check_query("   ")


def test_embargo_sends_nothing_and_returns_the_plan(cli, use):
    """Review Focus 3: --embargo makes zero requests."""
    transport = use(replay())
    code, out = cli("sources", "search", TOPIC, "-k", "5", "--year", "2019-2023", "--embargo")
    assert code == 0 and transport.requests == []
    data = out["data"]
    assert data["embargo"] is True and data["results"] == [] and data["requests_sent"] == 0
    assert [p["source"] for p in data["plan"]] == ["openalex", "arxiv", "crossref", "core"]
    assert all(p["url"].startswith("https://") for p in data["plan"])
    assert "publication_year:2019-2023" in data["plan"][0]["url"]


def test_embargo_needs_no_data_folder_and_builds_no_transport(cli, no_transport):
    code, out = cli("sources", "search", TOPIC, "--source", "dblp", "--embargo", data=False)
    assert code == 0 and out["data"]["plan"][0]["host"] == "sparql.dblp.org"


def test_year_and_k_are_checked(cli, use):
    use(replay())
    code, out = cli("sources", "search", TOPIC, "--year", "20x9", "--embargo")
    assert code == 2 and "--year 2019-2023" in out["error"]["fix"]
    code, out = cli("sources", "search", TOPIC, "-k", "500", "--embargo")
    assert code == 0 and out["data"]["k"] == 50 and any("-k must be" in w for w in out["warnings"])
    assert discover.parse_years("2023-2019") == (2019, 2023) and discover.parse_years("2021") == (2021, 2021)


def test_no_query_is_a_usage_error(cli, no_transport):
    code, out = cli("sources", "search")
    assert code == 2


# --------------------------------------------------------------------------- the library


def test_in_library_names_the_entry_the_library_already_holds(cli, use, paths):
    by_id = add_entry(paths, title="Ragas: automated evaluation", arxiv="2309.15217")
    by_title = add_entry(paths, title="Active Retrieval Augmented Generation", author="Zhengbao Jiang")
    add_entry(paths, title="Benchmarking Retrieval-Augmented Generation for Medicine", author="Someone Else")
    use(replay())
    code, out = cli("sources", "search", TOPIC, "-k", "5", *THREE)
    assert code == 0
    found = {r["title"][:20]: r["in_library"] for r in out["data"]["results"] if r["in_library"]}
    assert found == {"Ragas: Automated Eva": by_id, "Active Retrieval Aug": by_title}   # a different first author: no


def test_in_library_is_null_on_a_fresh_data_folder(cli, use):
    use(replay())
    code, out = cli("sources", "search", TOPIC, "-k", "5", *THREE)
    assert code == 0 and all(r["in_library"] is None for r in out["data"]["results"])


def test_the_four_default_sources_answer_and_core_joins_by_its_arxiv_copy(cli, use):
    transport = use(replay())
    code, out = cli("sources", "search", TOPIC, "-k", "5")
    assert code == 0 and [s["status"] for s in out["data"]["searched"]] == ["ok"] * 4
    corrective = next(r for r in out["data"]["results"] if r["title"] == "Corrective Retrieval Augmented Generation")
    assert corrective["sources"] == ["openalex", "core"] and corrective["ids"]["arxiv"] == "2401.15884"
    dynamic = [r for r in out["data"]["results"] if r["title"] == "Dynamic Retrieval-Augmented Generation"]
    assert len(dynamic) == 1                                     # CORE's two copies are one work
    assert len(transport.requests) == 4
