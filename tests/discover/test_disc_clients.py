"""The new source clients (dblp SPARQL, CORE) and the topic, reference and citing searches, on recorded answers."""
import json
import urllib.parse

import pytest
from disckit import ATTENTION_W, DBLP_TITLE, FAILURES, FALLBACK, NO_HIT, NO_HIT_ANY, NO_HIT_FIRST, TOPIC, replay

from brutal_scholar.http import HOST_INTERVAL, HttpResponse, ReplayTransport
from brutal_scholar.sources import arxiv as arxiv_mod
from brutal_scholar.sources import dblp as dblp_mod
from brutal_scholar.sources.arxiv import ArxivClient, specific_words, topic_queries, topic_words
from brutal_scholar.sources.core import CoreClient, parse_hit, search_url
from brutal_scholar.sources.dblp import DblpClient, normalise_stream_key
from brutal_scholar.sources.openalex import OpenAlexClient


def _query(url: str) -> str:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["query"][0]


# --------------------------------------------------------------------------- pacing


def test_dblp_and_core_are_paced_as_they_ask():
    assert HOST_INTERVAL["sparql.dblp.org"] == 10.0          # robots.txt: Crawl-delay: 10
    assert HOST_INTERVAL["api.core.ac.uk"] == 3.1


# --------------------------------------------------------------------------- dblp


@pytest.mark.parametrize("given, key", [
    ("iclr", "conf/iclr"), ("conf/iclr", "conf/iclr"), ("journals/jmlr", "journals/jmlr"),
    ("https://dblp.org/streams/conf/nips", "conf/nips"), ("https://dblp.org/db/conf/acl/index.html", "conf/acl"),
    (" ICLR ", "conf/iclr"),
])
def test_dblp_stream_keys(given, key):
    assert normalise_stream_key(given) == key


@pytest.mark.parametrize("bad", ["", "conf/", "conf/iclr> } DROP", "conf/ic lr", "persons/x", "../conf/iclr",
                                 'conf/a"b', "conf/iclr/2024/extra"])
def test_a_malformed_stream_key_never_reaches_a_query(bad):
    transport = ReplayTransport()
    client = DblpClient(transport)
    assert client.by_venue_year(bad, 2024) == []
    assert client.last.status == "error" and transport.requests == []


def test_dblp_venue_year_gives_papers_in_byline_order():
    transport = replay()
    client = DblpClient(transport)
    works = client.by_venue_year("iclr", 2024, limit=5)          # a bare key is a conference
    assert client.last.status == "ok" and len(works) == 5
    url = transport.requests[0]["url"]
    assert url.startswith("https://sparql.dblp.org/sparql?query=") and url.endswith("&format=json")
    assert transport.requests[0]["accept"] == "application/sparql-results+json"
    q = _query(url)
    assert "<https://dblp.org/streams/conf/iclr>" in q and 'STR(?yy) = "2024"' in q and "LIMIT 5" in q
    first = works[0]
    assert first.source == "dblp" and first.year == 2024 and first.venue == "ICLR"
    assert first.title == "TD-MPC2: Scalable, Robust World Models for Continuous Control"    # dblp's full stop dropped
    assert [a.name for a in first.authors] == ["Nicklas Hansen", "Hao Su", "Xiaolong Wang"]  # "0001" homonym marks dropped
    assert first.ids.dblp == "conf/iclr/00010024" and first.abstract is None
    assert first.extra["url"].startswith("https://openreview.net/forum?id=")


def test_dblp_title_search_puts_authors_back_in_order_and_lowercases_dois():
    transport = replay()
    works = DblpClient(transport).search_title(DBLP_TITLE, limit=5)
    assert len(works) == 5
    q = _query(transport.requests[0]["url"])
    assert 'CONTAINS(?lt, "oversmoothing")' in q.split("&&")[0]           # the rarest word is tested first
    assert all(w in q for w in ("graph", "neural", "network"))
    assert "yearOfPublication ?yy" not in q.split("} LIMIT")[0]            # no year join unless asked
    zhuo = works[0]
    assert [a.name for a in zhuo.authors] == ["Zhijian Zhuo", "Yifei Wang", "Jinwen Ma", "Yisen Wang"]
    with_doi = next(w for w in works if w.ids.doi)
    assert with_doi.ids.doi == with_doi.ids.doi.lower() and with_doi.ids.doi.startswith("10.")


def test_dblp_title_words_cannot_break_out_of_the_query():
    words = dblp_mod.title_words('graph" } ; DROP ALL ; { "x\\ oversmoothing')
    assert all(w.isalnum() for w in words)
    q = dblp_mod.title_query(words, 5, (2019, 2023))
    assert '" }' not in q.replace('"oversmoothing")', "") and "\\" not in q
    assert 'STR(?yy) >= "2019"' in q and "dblp:yearOfPublication ?yy" in q


def test_dblp_parses_typed_years_and_signatures_with_gaps():
    row = {"p": {"value": "https://dblp.org/rec/journals/corr/abs-1706-03762"}, "t": {"value": "Attention Is All You Need."},
           "y": {"value": "2017", "datatype": "http://www.w3.org/2001/XMLSchema#gYear"},
           "d": {"value": "https://doi.org/10.48550/ARXIV.1706.03762"},
           "e": {"value": "http://arxiv.org/abs/1706.03762"},
           "names": {"value": "2=Noam Shazeer|1=Ashish Vaswani|1=Ashish Vaswani|Lukasz Kaiser"}}
    w = dblp_mod.parse_row(row)
    assert w.title == "Attention Is All You Need" and w.year == 2017
    assert w.ids.arxiv == "1706.03762" and w.ids.doi is None                # an arXiv DOI is the arXiv ID
    assert [a.name for a in w.authors] == ["Ashish Vaswani", "Noam Shazeer", "Lukasz Kaiser"]


def test_dblp_resting_or_down_is_deferred_never_raised():
    transport = ReplayTransport()
    client = DblpClient(transport)
    url = dblp_mod.query_url(dblp_mod.venue_year_query("conf/iclr", 2025, 50))
    transport.add(url, status=0, error="cooling-off: sparql.dblp.org rate limited, 200 s left")
    assert client.by_venue_year("conf/iclr", 2025) == []
    assert client.last.status == "deferred"
    transport.add(url, status=200, body="<html>Making sure you're not a bot!</html>",
                  headers={"Content-Type": "text/html"})
    assert client.by_venue_year("conf/iclr", 2025) == [] and client.last.reason == "blocked by a bot check"


def test_dblp_bad_year_is_an_error_without_a_request():
    transport = ReplayTransport()
    client = DblpClient(transport)
    for year in ("2024", 1500, True):
        assert client.by_venue_year("conf/iclr", year) == [] and client.last.status == "error"
    assert transport.requests == []


# --------------------------------------------------------------------------- CORE


def test_core_429_recorded_live_is_a_deferral():
    transport = ReplayTransport(FAILURES)
    lookup = CoreClient(transport).search(TOPIC, 5)
    assert lookup.status == "deferred" and lookup.reason == "rate limited"


def test_core_search_url_and_year_range():
    assert search_url("graph oversmoothing", 5) == "https://api.core.ac.uk/v3/search/works?q=graph%20oversmoothing&limit=5"
    url = search_url("graph oversmoothing", 5, (2019, 2023))
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["q"][0]
    assert q == "(graph oversmoothing) AND yearPublished>=2019 AND yearPublished<=2023"


def test_core_hit_keeps_metadata_and_never_the_full_text():
    hit = {"id": 42, "title": " A  Study ", "authors": [{"name": "Doe, Jane"}, {"name": ""}], "yearPublished": 2021,
           "abstract": "An abstract.", "doi": "10.1000/ABC", "arxivId": "2101.00001v2",
           "downloadUrl": "https://core.ac.uk/download/42.pdf", "fullText": "SECRET FULL TEXT " * 100,
           "journals": [{"title": "Journal of Tests"}], "publisher": "Pub"}
    w = parse_hit(hit)
    assert w.title == "A Study" and [a.name for a in w.authors] == ["Doe, Jane"] and w.year == 2021
    assert w.ids.doi == "10.1000/abc" and w.ids.arxiv == "2101.00001" and w.venue == "Journal of Tests"
    assert w.oa.is_oa and w.oa.url == "https://core.ac.uk/download/42.pdf"
    assert "SECRET FULL TEXT" not in json.dumps(w.to_dict())
    assert w.extra["core_id"] == 42 and w.extra["landing_url"] == "https://core.ac.uk/works/42"


def test_core_hit_without_a_download_link_is_not_called_open_access():
    w = parse_hit({"id": 7, "title": "T", "identifiers": [{"type": "DOI", "identifier": "10.1/x"}],
                   "publishedDate": "2019-05-01T00:00:00"})
    assert w.oa is None and w.ids.doi == "10.1/x" and w.year == 2019


# --------------------------------------------------------------------------- OpenAlex additions


def test_openalex_topic_search_and_year_filter():
    transport = replay()
    lookup = OpenAlexClient(transport).topic_search(TOPIC, 5)
    assert lookup.status == "ok" and len(lookup.works) == 5
    assert lookup.works[0].title == "Active Retrieval Augmented Generation"
    assert transport.requests[0]["purpose"] == "openalex: topic search"
    seen = []

    class Down(ReplayTransport):
        def get(self, url, **kw):
            seen.append(url)
            return HttpResponse(url=url, error="network: down")
    assert OpenAlexClient(Down()).topic_search(TOPIC, 5, (2019, 2023)).status == "deferred"
    assert "&filter=publication_year:2019-2023&" in seen[0]


def test_openalex_topic_search_spends_no_request_when_the_budget_is_gone():
    transport = replay(budget=0)
    lookup = OpenAlexClient(transport).topic_search(TOPIC, 5)
    assert lookup.status == "deferred" and lookup.reason == "budget spent for today"
    assert transport.requests == []


def test_openalex_references_and_citing_works():
    transport = replay()
    client = OpenAlexClient(transport)
    refs = client.references(ATTENTION_W, 5)
    assert refs.status == "ok" and refs.total == 94
    assert refs.works[0].title == "Deep Residual Learning for Image Recognition"
    assert "filter=cited_by:W2626778328&sort=cited_by_count:desc&per_page=5" in transport.requests[0]["url"]
    cites = client.citing("https://openalex.org/" + ATTENTION_W, 5)
    assert cites.status == "ok" and cites.total > 100_000
    assert "filter=cites:W2626778328" in transport.requests[1]["url"]
    assert client.references("not-an-id").status == "error"
    assert OpenAlexClient(replay(budget=0)).citing(ATTENTION_W).status == "deferred"


# --------------------------------------------------------------------------- arXiv addition


def test_arxiv_topic_search_ands_the_content_words():
    transport = replay()
    lookup = ArxivClient(transport).search(TOPIC, 5)
    assert lookup.status == "ok" and len(lookup.works) == 5
    url = transport.requests[0]["url"]
    assert "search_query=all:retrieval%20AND%20all:augmented%20AND%20all:generation" in url
    assert "sortBy=relevance" in url and transport.requests[0]["purpose"] == "arxiv: topic search"
    assert len(transport.requests) == 1                          # it found something: no fallback
    assert lookup.sent == ["all:retrieval AND all:augmented AND all:generation"]


def test_arxiv_topic_words_drop_operators_and_cap_the_count():
    assert topic_words("the AND or NOT andnot method for graphs") == ["method", "graphs"]
    assert len(topic_words("a b c d e f g h i j k")) == 8
    assert topic_words('"quoted" (brackets) [x]') == ["quoted", "brackets", "x"]
    assert topic_words("dense versus sparse retrievers during decoding across domains") == [
        "dense", "sparse", "retrievers", "decoding", "domains"]


def test_arxiv_requires_the_three_most_specific_words_and_ranks_by_all_of_them():
    first, fallback = topic_queries(NO_HIT, (2020, 2025))
    assert (first, fallback) == (NO_HIT_FIRST, NO_HIT_ANY)
    # Generic research words are never required, however long: they only rank. The rest go by length.
    first, _ = topic_queries("improving evaluation performance of hallucination detectors")
    assert first == ("all:hallucination AND all:detectors AND (all:improving OR all:evaluation OR all:performance "
                     "OR all:hallucination OR all:detectors)")
    assert specific_words(["large", "language", "model", "hallucination", "probes"]) == ["hallucination", "probes"]
    assert specific_words(["deep", "learning", "model"]) == ["deep", "learning", "model"]   # nothing but generic
    # Three specific words or fewer: every word required, as before; the fallback asks for any of them.
    assert topic_queries(TOPIC) == ["all:retrieval AND all:augmented AND all:generation",
                                    "(all:retrieval OR all:augmented OR all:generation)"]
    assert topic_queries("transformers") == ["all:transformers"]        # one word: nothing looser to try
    assert topic_queries("the of and") == []


def test_arxiv_falls_back_once_when_the_first_query_finds_nothing():
    transport = replay(extra=(FALLBACK,))
    lookup = ArxivClient(transport).search(NO_HIT, 5, (2020, 2025))
    assert lookup.status == "ok" and len(lookup.works) == 5
    assert lookup.sent == [NO_HIT_FIRST, NO_HIT_ANY]
    assert [r["purpose"] for r in transport.requests] == ["arxiv: topic search", "arxiv: topic search, fallback"]
    for r in transport.requests:                                 # -k and --year hold for both requests
        assert r["url"].endswith("&sortBy=relevance&max_results=5") and "submittedDate:%5B2020" in r["url"]


def test_arxiv_sends_no_second_fallback_and_none_after_a_refusal():
    transport = ReplayTransport(FALLBACK)
    empty = transport.responses[next(u for u in transport.responses if "all:retrieval%20AND" in u)]
    transport.responses[next(u for u in transport.responses if u.startswith(f"{arxiv_mod.API}?search_query=%28"))] = empty
    lookup = ArxivClient(transport).search(NO_HIT, 5, (2020, 2025))
    assert lookup.status == "not_found" and len(transport.requests) == 2 and lookup.sent == [NO_HIT_FIRST, NO_HIT_ANY]

    refused = ReplayTransport()
    first_url = next(u for u in transport.responses if "all:retrieval%20AND" in u)
    refused.add(first_url, status=429, body="Rate exceeded.", headers={"Content-Type": "text/plain"})
    lookup = ArxivClient(refused).search(NO_HIT, 5, (2020, 2025))
    assert lookup.status == "deferred" and len(refused.requests) == 1 and lookup.sent == [NO_HIT_FIRST]


def test_core_search_on_its_recorded_answer():
    transport = replay()
    lookup = CoreClient(transport).search(TOPIC, 5)
    assert lookup.status == "ok" and len(lookup.works) == 5
    assert transport.requests[0] == {"url": "https://api.core.ac.uk/v3/search/works?q=retrieval%20augmented%20generation"
                                            "&limit=5", "accept": "application/json", "purpose": "core: search"}
    first = lookup.works[0]
    assert first.title.startswith("Advancing Retrosynthesis") and first.ids.doi == "10.1609/aaai.v39i19.34203"
    assert first.oa is None                                      # CORE gave no download link for it
    dynamic = lookup.works[1]
    assert dynamic.ids.arxiv == "2312.08976" and dynamic.oa.url == "https://core.ac.uk/download/615376679.pdf"
    assert lookup.works[4].ids.arxiv == "2401.15884"             # named only as oai:arxiv.org:2401.15884
    assert all(w.abstract for w in lookup.works)
