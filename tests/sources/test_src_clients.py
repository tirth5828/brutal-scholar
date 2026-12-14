"""The three source clients, on answers recorded from the live sources on 2026-12-04.

fixtures/*.json were written by record_fixtures.py (17 anonymous requests). The
few inline bodies below are hand-written and say so.
"""
import json

import pytest
from srckit import CountingTransport

from brutal_scholar.http import HttpResponse, ReplayTransport, UnknownRequest
from brutal_scholar.model import Resolved
from brutal_scholar.sources import ArxivClient, CrossrefClient, OpenAlexClient, Sources, query_words
from brutal_scholar.sources import arxiv as arxiv_mod
from brutal_scholar.sources.openalex import abstract_from_index

BERT = "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"


# --------------------------------------------------------------------------- arXiv


def test_arxiv_by_id_gives_a_normalised_record(sources, replay):
    lookup = sources.arxiv.by_id("arXiv:1706.03762v5")           # prefix and version are ignored
    assert lookup.ok and lookup.source == "arxiv"
    w = lookup.work
    assert w.title == "Attention Is All You Need"
    assert [a.name for a in w.authors][:2] == ["Ashish Vaswani", "Noam Shazeer"] and len(w.authors) == 8
    assert w.year == 2017 and w.venue is None
    assert w.abstract.startswith("The dominant sequence transduction models") and "\n" not in w.abstract
    assert w.ids.arxiv == "1706.03762" and w.ids.doi is None
    assert w.extra["version"] == "v7" and w.extra["primary_category"] == "cs.CL"
    assert w.oa.is_oa and w.oa.url == "https://arxiv.org/pdf/1706.03762v7"
    assert replay.requests == [{"url": "https://export.arxiv.org/api/query?id_list=1706.03762",
                                "accept": "application/atom+xml", "purpose": "arxiv: record by ID"}]


def test_arxiv_old_style_id_with_doi_and_journal_reference(sources):
    w = sources.arxiv.by_id("hep-th/9711200").work
    assert w.title == "The Large N Limit of Superconformal Field Theories and Supergravity"
    assert w.ids.arxiv == "hep-th/9711200" and w.ids.doi == "10.1023/a:1026654312961"
    assert w.venue == "Adv.Theor.Math.Phys.2:231-252,1998" and w.year == 1997
    assert [a.name for a in w.authors] == ["Juan M. Maldacena"]
    assert w.extra["version"] == "v3" and w.extra["primary_category"] == "hep-th"


def test_arxiv_asks_once_per_id_in_a_process(sources, replay):
    sources.arxiv.by_id("1706.03762")
    sources.arxiv.by_id("1706.03762v2")
    assert len(replay.requests) == 1


def test_arxiv_many_ids_go_in_one_request_and_feed_later_lookups(sources, replay):
    found = sources.arxiv.by_ids(["1810.04805", "2005.11401v4", "1810.04805"])
    assert len(replay.requests) == 1
    assert replay.requests[0]["url"] == "https://export.arxiv.org/api/query?id_list=1810.04805,2005.11401&max_results=2"
    assert found["1810.04805"].work.title == BERT
    assert found["2005.11401"].work.title.startswith("Retrieval-Augmented Generation")
    assert sources.arxiv.by_id("2005.11401").work.year == 2020 and len(replay.requests) == 1


def test_arxiv_title_search(sources, replay):
    lookup = sources.arxiv.search_title("Attention Is All You Need")
    assert lookup.ok and len(lookup.works) == 5
    assert lookup.works[0].ids.arxiv == "1706.03762"
    # Punctuation is query syntax at arXiv: the title goes as plain words and still finds the paper.
    bert = sources.arxiv.search_title(BERT)
    assert "ti:%22BERT%20Pre%20training%20of%20Deep" in replay.requests[-1]["url"]
    assert [w.ids.arxiv for w in bert.works] == ["1810.04805"]


def test_arxiv_reports_a_malformed_id_as_an_entry_titled_error(replay):
    """The recorded 400: one Atom entry whose title is "Error"."""
    r = replay.get(f"{arxiv_mod.API}?id_list=not-an-id", accept=arxiv_mod.ACCEPT)
    assert r.status == 400
    works, problem = arxiv_mod.parse_feed(r.body)
    assert works == [] and problem == "incorrect id format for not-an-id"


def test_arxiv_client_never_sends_something_that_is_not_an_id():
    transport = CountingTransport()
    client = ArxivClient(transport)
    for bad in ("not-an-id", "", "1706.03762; DROP", "../../etc/passwd", "10.1000/xyz"):
        assert client.by_id(bad).status == "error"
    assert client.search_title("  ?!  ").status == "error"
    assert transport.calls == []


def test_arxiv_error_entry_with_status_200_and_an_empty_feed():
    """Hand-written bodies: arXiv has also sent the Error entry with status 200; no hit is an empty feed."""
    feed = ("<?xml version='1.0' encoding='UTF-8'?><feed xmlns=\"http://www.w3.org/2005/Atom\">{}</feed>")
    error = feed.format("<entry><id>http://arxiv.org/api/errors#x</id><title>Error</title>"
                        "<summary>bad query</summary></entry>")
    t = ReplayTransport()
    t.add(f"{arxiv_mod.API}?id_list=2912.99999", body=feed.format(""))
    t.add(f"{arxiv_mod.API}?id_list=2912.99998", body=error)
    client = ArxivClient(t)
    assert client.by_id("2912.99999").status == "not_found"
    lookup = client.by_id("2912.99998")
    assert lookup.status == "error" and lookup.reason == "bad query"


def test_arxiv_feed_with_a_dtd_or_another_encoding_is_refused():
    """Hand-written attacks: entity expansion and external entities both need a DTD."""
    bomb = (b"<?xml version='1.0'?><!DOCTYPE feed [<!ENTITY a 'aaaaaaaaaa'><!ENTITY b '&a;&a;&a;&a;'>]>"
            b"<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>&b;</title></entry></feed>")
    assert arxiv_mod.parse_feed(bomb) == ([], "unexpected XML")
    xxe = (b"<?xml version='1.0'?><!DOCTYPE feed [<!ENTITY x SYSTEM 'file:///c:/windows/win.ini'>]>"
           b"<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>&x;</title></entry></feed>")
    assert arxiv_mod.parse_feed(xxe) == ([], "unexpected XML")
    hidden = "<?xml version='1.0' encoding='utf-16'?><feed/>".encode("utf-16")
    assert arxiv_mod.parse_feed(hidden) == ([], "unexpected XML")
    assert arxiv_mod.parse_feed(b"<?xml version='1.0' encoding='cp037'?><feed/>") == ([], "unexpected XML")
    assert arxiv_mod.parse_feed(b"<feed><unclosed></feed>")[1].startswith("unreadable XML")


# --------------------------------------------------------------------------- OpenAlex


def test_openalex_work_by_doi(sources, replay):
    lookup = sources.openalex.by_doi("https://doi.org/10.18653/v1/N19-1423")
    w = lookup.work
    assert lookup.ok and w.source == "openalex" and w.title == BERT
    assert w.year == 2019 and "North American Chapter" in w.venue
    assert w.ids.doi == "10.18653/v1/n19-1423" and w.ids.openalex == "W2963341956"
    assert len(w.authors) == 4 and w.authors[0].name == "Jacob Devlin" and w.authors[3].name == "Kristina Toutanova"
    assert w.authors[0].openalex == "A5057457287" and w.authors[0].orcid is None
    assert w.oa.is_oa is True and w.oa.license == "cc-by" and w.oa.url == "https://doi.org/10.18653/v1/n19-1423"
    assert w.abstract.startswith("We introduce a new language representation model called BERT")
    assert w.extra["cited_by_count"] > 90000
    assert replay.requests[0]["url"].startswith("https://api.openalex.org/works/doi:10.18653/v1/n19-1423?select=")


def test_openalex_arxiv_doi_gives_the_arxiv_id_orcid_and_author_ids(sources):
    w = sources.openalex.by_doi("10.48550/arXiv.1706.03762").work
    assert w.title == "Attention Is All You Need" and w.year == 2017
    assert w.ids.arxiv == "1706.03762" and w.ids.openalex == "W2626778328"
    assert w.authors[0].name == "Ashish Vaswani" and w.authors[0].orcid == "0000-0002-7794-2085"
    assert w.authors[0].openalex == "A5103024730"
    assert w.venue == "neural information processing systems"


def test_openalex_work_by_id(sources, replay):
    assert sources.openalex.by_id("https://openalex.org/W2963341956").work.title == BERT
    assert replay.requests[0]["url"].startswith("https://api.openalex.org/works/W2963341956?select=")
    assert sources.openalex.by_id("not-a-work").status == "error" and len(replay.requests) == 1


def test_openalex_search_and_its_notice_to_agents_goes_nowhere(sources, replay):
    lookup = sources.openalex.search("Attention Is All You Need")
    assert [w.title for w in lookup.works][:2] == ["Attention Is All You Need",
                                                    "Attention Is All You Need In Speech Separation"]
    assert lookup.works[0].ids.openalex == "W2626778328"
    # The recorded answer's `meta.notice` tells "an AI agent" to request a key with its user's email.
    # It is a source's text, not an instruction: the client reads `results` only.
    raw = replay.responses[replay.requests[0]["url"]]["body"]
    assert "api-keys" in raw and "api-keys" not in json.dumps([w.to_dict() for w in lookup.works])
    assert "api_key" not in replay.requests[0]["url"] and "mailto" not in replay.requests[0]["url"]


def test_openalex_no_hit_and_missing_doi(sources):
    nothing = sources.openalex.search("Tracking Zebra Migration with Satellite Collars and Bakery Sourdough Starters")
    assert nothing.status == "not_found" and nothing.works == []
    assert sources.openalex.by_doi("10.9999/no-such-doi-fixture-0001").status == "not_found"
    assert sources.openalex.by_doi("not a doi").status == "error"


def test_openalex_search_is_deferred_without_a_request_when_the_budget_is_spent():
    transport = CountingTransport(budget=0)
    lookup = OpenAlexClient(transport).search("Attention Is All You Need")
    assert lookup.status == "deferred" and "budget" in lookup.reason
    assert transport.calls == []


def test_openalex_abstract_is_rebuilt_from_the_inverted_index():
    assert abstract_from_index({"world": [1, 3], "Hello": [0], "again": [2]}) == "Hello world again world"
    assert abstract_from_index(None) is None and abstract_from_index({}) is None


# --------------------------------------------------------------------------- Crossref


def test_crossref_work_by_doi(sources, replay):
    w = sources.crossref.by_doi("10.18653/v1/N19-1423").work
    assert w.source == "crossref" and w.title == BERT and w.year == 2019
    assert w.venue.startswith("Proceedings of the 2019 Conference of the North American Chapter")
    assert [a.name for a in w.authors] == ["Jacob Devlin", "Ming-Wei Chang", "Kenton Lee", "Kristina Toutanova"]
    assert w.ids.doi == "10.18653/v1/n19-1423"
    assert replay.requests[0]["url"] == "https://api.crossref.org/works/10.18653%2Fv1%2Fn19-1423"   # DOI URL-encoded

    nature = sources.crossref.by_doi("doi:10.1038/nature14539".replace("doi:", "")).work
    assert (nature.title, nature.venue, nature.year) == ("Deep learning", "Nature", 2015)
    assert [a.name for a in nature.authors] == ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"]


def test_crossref_is_not_asked_for_an_arxiv_doi():
    transport = CountingTransport()
    lookup = CrossrefClient(transport).by_doi("10.48550/arXiv.1706.03762")
    assert lookup.status == "not_found" and transport.calls == []


def test_crossref_missing_doi_and_bibliographic_query(sources, replay):
    assert sources.crossref.by_doi("10.9999/no-such-doi-fixture-0001").status == "not_found"
    lookup = sources.crossref.search("Attention Is All You Need Vaswani 2017")
    assert lookup.ok and len(lookup.works) == 5
    assert "query.bibliographic=Attention%20Is%20All%20You%20Need%20Vaswani%202017&rows=5" in replay.requests[-1]["url"]
    first = lookup.works[0]
    assert first.title == "Attention Is All You Need" and first.authors[0].name == "Ashish Vaswani"
    assert first.abstract.startswith("The dominant sequence transduction models") and "<" not in first.abstract


# --------------------------------------------------------------------------- shared behaviour


@pytest.mark.parametrize("response, status, reason", [
    (HttpResponse(status=429, headers={"Retry-After": "30"}), "deferred", "rate limited"),
    (HttpResponse(status=0, error="network: URLError: no route"), "deferred", "network down"),
    (HttpResponse(status=0, error="cooling-off: api.openalex.org rate limited, 200 s left"), "deferred",
     "source resting (rate limited, 200 s left)"),
    (HttpResponse(status=0, error="cooling-off: api.openalex.org server error, 287 s left"), "deferred",
     "source resting (server error, 287 s left)"),
    (HttpResponse(status=0, error="cooling-off"), "deferred", "source resting"),
    (HttpResponse(status=503), "deferred", "source error (HTTP 503)"),
    (HttpResponse(status=403, headers={"Content-Type": "application/json"}), "deferred", "refused by the source"),
    (HttpResponse(status=200, headers={"Content-Type": "text/html"}, body=b"<html>Just a moment...</html>"),
     "deferred", "blocked by a bot check"),
    (HttpResponse(status=200, headers={"Content-Type": "application/json"}, body=b"[1, 2]"), "deferred",
     "unexpected answer"),
    (HttpResponse(status=404), "not_found", ""),
])
def test_every_client_turns_a_bad_answer_into_a_status_never_an_exception(response, status, reason):
    class One:
        def get(self, url, *, accept="application/json", purpose=""):
            response.accept = accept
            return response

    s = Sources(One())
    lookups = [s.openalex.by_doi("10.1/x"), s.openalex.by_id("W1"), s.openalex.search("some title here"),
               s.crossref.by_doi("10.1/x"), s.crossref.search("some title here")]
    if response.status != 200 or b"html" in response.body:
        lookups += [s.arxiv.by_id("2301.00001"), s.arxiv.search_title("some title here")]
    for lookup in lookups:
        assert (lookup.status, lookup.reason) == (status, reason), lookup


def test_replay_raises_on_a_url_nobody_recorded(sources):
    with pytest.raises(UnknownRequest):
        sources.arxiv.by_id("2301.00001")


def test_a_work_becomes_a_resolved_with_every_field_credited(sources):
    r = sources.openalex.by_doi("10.18653/v1/n19-1423").work.to_resolved()
    assert isinstance(r, Resolved) and r.state == "resolved"
    assert r.sources == {k: "openalex" for k in ("title", "authors", "venue", "year", "abstract", "oa")}


def test_query_words():
    assert query_words("BERT: Pre-training of “Deep” Models (v2)") == "BERT Pre training of Deep Models v2"
    assert query_words("  ") == ""
