"""`sources refs | cites | get | fetch | budget` on recorded answers and generated PDFs."""
import base64
import json

import pytest
from disckit import ATTENTION_PDF, ATTENTION_W, make_pdf, replay
from disckit import no_transport, paths, use  # noqa: F401  (fixtures)

from brutal_scholar import discover
from brutal_scholar.contracts import PAGE_MARK
from brutal_scholar.errors import BSError
from brutal_scholar.http import HttpResponse, ReplayTransport
from brutal_scholar.model import Ids
from brutal_scholar.sources.openalex import BASE, SELECT


def _oa_work(doi: str, *, title: str, is_oa: bool, pdf_url: str | None = None, wid: str = "W1") -> dict:
    """An OpenAlex work record, written by hand."""
    best = {"is_oa": is_oa, "pdf_url": pdf_url, "landing_page_url": "https://example.org/landing",
            "license": "cc-by" if is_oa else None} if is_oa else None
    return {"id": f"https://openalex.org/{wid}", "doi": f"https://doi.org/{doi}", "title": title,
            "publication_year": 2020, "authorships": [{"author": {"display_name": "Jane Doe"}}],
            "open_access": {"is_oa": is_oa}, "best_oa_location": best, "primary_location": {}, "locations": []}


def _openalex_url(doi: str) -> str:
    import urllib.parse
    return f"{BASE}/works/doi:{urllib.parse.quote(doi.lower(), safe='/')}?select={SELECT}"


def _serve_pdf(transport, url: str, data: bytes, status: int = 200, ctype: str = "application/pdf") -> None:
    transport.responses[url] = {"url": url, "status": status, "headers": {"Content-Type": ctype},
                                "body_b64": base64.b64encode(data).decode("ascii")}


# --------------------------------------------------------------------------- refs and cites


def test_refs_lists_the_works_cited_most_cited_first(cli, use):
    transport = use(replay())
    code, out = cli("sources", "refs", "1706.03762", "-k", "5", "--purpose", "review-r1")
    assert code == 0, out
    data = out["data"]
    assert data["found"] and data["total"] == 94 and data["direction"] == "refs"
    assert data["work"]["title"] == "Attention Is All You Need" and data["work"]["ids"]["openalex"] == ATTENTION_W
    assert [r["title"] for r in data["results"]][:2] == ["Deep Residual Learning for Image Recognition",
                                                        "Adam: A Method for Stochastic Optimization"]
    assert all(r["in_library"] is None for r in data["results"])
    assert [s["step"] for s in data["searched"]] == ["the work", "references"]
    assert all(r["purpose"].startswith("review-r1 | ") for r in transport.requests)


def test_cites_lists_the_citing_works(cli, use):
    use(replay())
    code, out = cli("sources", "cites", "10.48550/arXiv.1706.03762", "-k", "5")
    assert code == 0 and out["data"]["total"] > 100_000 and len(out["data"]["results"]) == 5
    assert out["data"]["results"][0]["title"].startswith("Highly accurate protein structure prediction")


def test_refs_of_a_work_openalex_does_not_know_is_an_empty_answer(cli, use):
    use(replay())
    code, out = cli("sources", "refs", "10.9999/no-such-doi-fixture-0001")
    assert code == 0 and out["data"]["found"] is False and out["data"]["results"] == []
    assert any("does not know this work" in w for w in out["warnings"])


def test_refs_with_the_budget_spent_is_deferred_after_the_free_lookup(cli, use):
    transport = use(replay(budget=0))
    code, out = cli("sources", "refs", "1706.03762", "-k", "5")
    assert code == 0 and out["data"]["found"] is True and out["data"]["results"] == []
    assert out["data"]["deferred"] == [{"source": "openalex", "step": "references", "reason": "budget spent for today"}]
    assert len(transport.requests) == 1                                     # only the free lookup by DOI


@pytest.mark.parametrize("bad", ["not an id", "10.", "W12x", ""])
def test_a_malformed_id_is_a_usage_error_before_any_request(cli, no_transport, bad):
    for action in ("refs", "cites", "get", "fetch"):
        code, out = cli("sources", action, bad)
        assert code == 2 and out["error"]["code"] == "USAGE"


@pytest.mark.parametrize("given, ids", [
    ("W2626778328", Ids(openalex="W2626778328")), ("https://openalex.org/w2626778328", Ids(openalex="W2626778328")),
    ("arXiv:1706.03762v5", Ids(arxiv="1706.03762")), ("https://arxiv.org/abs/hep-th/9711200", Ids(arxiv="hep-th/9711200")),
    ("https://doi.org/10.18653/V1/N19-1423", Ids(doi="10.18653/v1/n19-1423", acl="n19-1423")),
    ("10.48550/arXiv.1706.03762", Ids(arxiv="1706.03762")),
])
def test_ids_are_read_in_every_usual_form(given, ids):
    assert discover.parse_id(given) == ids


# --------------------------------------------------------------------------- get


def test_get_joins_openalex_and_arxiv_for_one_work(cli, use):
    use(replay())
    code, out = cli("sources", "get", "1706.03762")
    assert code == 0
    w = out["data"]["work"]
    assert out["data"]["found"] and w["sources"] == ["openalex", "arxiv"]
    assert w["abstract"].startswith("The dominant sequence transduction models") and w["n_authors"] == 8
    assert w["oa"] is True and w["pdf_url"] == ATTENTION_PDF and w["year"] == 2017


def test_get_falls_back_to_crossref_when_openalex_has_nothing(cli, use):
    transport = replay()
    transport.add(_openalex_url("10.1038/nature14539"), status=404, body="{}", headers={"Content-Type": "application/json"})
    use(transport)
    code, out = cli("sources", "get", "10.1038/nature14539")
    assert code == 0 and out["data"]["work"]["sources"] == ["crossref"]
    assert out["data"]["work"]["title"] == "Deep learning"


RESTING = "cooling-off: api.openalex.org server error, 240 s left"
MALDACENA_DOI = "10.1023/a:1026654312961"                  # in arXiv's own record of hep-th/9711200
ATMP = "Advances in Theoretical and Mathematical Physics"


def _crossref_url(doi: str) -> str:
    import urllib.parse
    return f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='')}"


def _maldacena(transport, *, openalex: bool):
    """hep-th/9711200 with OpenAlex either answering (its record of the published version) or resting."""
    url = _openalex_url("10.48550/arxiv.hep-th/9711200")
    if openalex:
        record = _oa_work(MALDACENA_DOI, title="The Large N Limit of Superconformal Field Theories and Supergravity",
                          is_oa=False)
        record.update(publication_year=1998, primary_location={"source": {"display_name": ATMP}},
                      locations=[{"landing_page_url": "https://arxiv.org/abs/hep-th/9711200"}])
        transport.add(url, body=json.dumps(record), headers={"Content-Type": "application/json"})
    else:
        transport.add(url, status=0, error=RESTING)
    transport.add(_crossref_url(MALDACENA_DOI), headers={"Content-Type": "application/json"}, body=json.dumps(
        {"message": {"DOI": MALDACENA_DOI, "type": "journal-article", "container-title": [ATMP],
                     "title": ["The Large N Limit of Superconformal Field Theories and Supergravity"],
                     "author": [{"given": "Juan", "family": "Maldacena"}], "issued": {"date-parts": [[1998]]}}}))
    return transport


def _fields(work):
    return work["venue"], work["year"], work["ids"].get("doi"), work["ids"].get("arxiv")


def test_get_gives_the_same_venue_and_year_whether_or_not_openalex_answers(cli, use):
    """Regression (dry run, 2026-12-14): `sources get` gave the arXiv record's year and venue while
    OpenAlex rested after an outage, and the published version's once it was back. With OpenAlex
    resting, the DOI in arXiv's own record is looked up at Crossref, and the answer is the same."""
    use(_maldacena(replay(), openalex=True))
    code, out = cli("sources", "get", "hep-th/9711200")
    assert code == 0 and out["data"]["work"]["sources"] == ["openalex", "arxiv"]
    with_openalex = _fields(out["data"]["work"])
    transport = use(_maldacena(replay(), openalex=False))
    code, out = cli("sources", "get", "hep-th/9711200")
    assert code == 0 and out["data"]["work"]["sources"] == ["arxiv", "crossref"]
    assert _fields(out["data"]["work"]) == with_openalex == (ATMP, 1998, MALDACENA_DOI, "hep-th/9711200")
    assert out["data"]["deferred"][0]["source"] == "openalex"
    assert any("crossref: work by DOI" in r["purpose"] for r in transport.requests)


def test_get_of_a_preprint_while_openalex_rests_says_the_published_version_was_not_checked(cli, use):
    transport = replay()
    transport.add(_openalex_url("10.48550/arxiv.1706.03762"), status=0, error=RESTING)
    use(transport)
    code, out = cli("sources", "get", "1706.03762")
    w = out["data"]["work"]
    assert code == 0 and w["sources"] == ["arxiv"] and (w["venue"], w["year"]) == ("arXiv", 2017)
    assert out["data"]["deferred"] == [{"source": "openalex", "step": "the work",
                                        "reason": "source resting (server error, 240 s left)"}]
    assert any("published version was not checked" in x and "venue and year" in x for x in out["warnings"])


def test_get_with_openalex_answering_has_no_such_warning(cli, use):
    use(replay())
    code, out = cli("sources", "get", "1706.03762")
    assert code == 0 and not any("published version" in x for x in out["warnings"])


def test_get_by_a_publisher_doi_shows_that_doi(cli, use):
    use(replay())
    code, out = cli("sources", "get", "10.18653/v1/N19-1423")
    assert code == 0 and out["data"]["work"]["ids"]["doi"] == "10.18653/v1/n19-1423"


def test_get_by_an_arxiv_doi_keeps_the_doi_it_was_asked_for(cli, use):
    """Regression (dry run, 2026-12-13): `sources get 10.48550/arXiv.<id>` of a preprint gave no DOI at all.

    The arXiv DOI is moved to the arXiv key for matching (identity.normalise_ids), so a preprint
    with no publisher DOI came back with `ids.doi` missing although it was looked up by DOI.
    """
    use(replay())
    code, out = cli("sources", "get", "10.48550/arXiv.1706.03762")
    ids = out["data"]["work"]["ids"]
    assert code == 0 and ids["arxiv"] == "1706.03762"
    assert ids["doi"] == "10.48550/arxiv.1706.03762"
    code, by_id = cli("sources", "get", "1706.03762")            # asked by arXiv ID: no DOI is made up
    assert "doi" not in by_id["data"]["work"]["ids"]


def test_get_by_an_arxiv_doi_of_a_published_paper_keeps_it_beside_the_publisher_doi():
    from disckit import lookup, work
    from brutal_scholar.sources import ARXIV, OPENALEX

    class Clients:
        def __init__(self):
            self.openalex = type("OA", (), {"by_doi": lambda s, doi: lookup(
                OPENALEX, work(OPENALEX, "A Published Preprint", doi="10.18653/v1/2024.emnlp-main.1",
                               arxiv="2406.00001", openalex="W1", year=2024))})()
            self.arxiv = type("AX", (), {"by_id": lambda s, i: lookup(
                ARXIV, work(ARXIV, "A Published Preprint", arxiv="2406.00001", year=2024))})()
    ids, works, _searched, _deferred = discover._work_records("10.48550/arXiv.2406.00001", Clients())
    record = discover.combine(works)
    discover.keep_given_doi(record, "10.48550/arXiv.2406.00001")
    assert record["ids"]["doi"] == "10.18653/v1/2024.emnlp-main.1"
    assert record["ids"]["alt_dois"] == ["10.48550/arxiv.2406.00001"]


def test_get_of_an_unknown_id_is_found_false(cli, use):
    use(replay())
    code, out = cli("sources", "get", "10.9999/no-such-doi-fixture-0001")
    assert code == 0 and out["data"]["found"] is False and out["data"]["work"] is None


# --------------------------------------------------------------------------- fetch


def test_fetch_writes_the_pdf_its_record_and_page_anchored_text(cli, use, paths, tmp_path):
    transport = replay()
    _serve_pdf(transport, ATTENTION_PDF, make_pdf(tmp_path / "gen.pdf"))
    use(transport)
    code, out = cli("sources", "fetch", "arXiv:1706.03762", "--purpose", "idea-0003")
    assert code == 0, out
    data = out["data"]
    assert data["fetched"] is True and data["already"] is False and data["key"] == "arxiv-1706-03762"
    assert data["pages"] == 5
    pdf, meta, text = (paths.papers / f"arxiv-1706-03762.{ext}" for ext in ("pdf", "json", "md"))
    assert pdf.read_bytes().startswith(b"%PDF") and data["pdf"].endswith("arxiv-1706-03762.pdf")
    md = text.read_text(encoding="utf-8")
    assert md.startswith(PAGE_MARK.format(n=1)) and PAGE_MARK.format(n=5) in md and "sequence transduction" in md
    record = json.loads(meta.read_text(encoding="utf-8"))
    assert record["source_url"] == ATTENTION_PDF and record["source"] == "arxiv" and record["fetched_at"]
    assert record["pages"] == 5 and record["text"] == "arxiv-1706-03762.md" and record["work_id"] == "arxiv:1706.03762"
    assert "licence" in record and record["licence_note"]
    assert transport.requests[-1] == {"url": ATTENTION_PDF, "accept": "application/pdf",
                                      "purpose": "idea-0003 | arxiv: open-access PDF"}
    # A second fetch reads what is on disk and sends nothing.
    before = len(transport.requests)
    code, again = cli("sources", "fetch", "1706.03762")
    assert code == 0 and again["data"]["already"] is True and len(transport.requests) == before


def test_fetch_refuses_a_work_that_is_not_open_access(cli, use, paths):
    transport = replay()
    transport.add(_openalex_url("10.1234/closed"), body=json.dumps(_oa_work("10.1234/closed", title="A Closed Paper",
                                                                           is_oa=False)),
                  headers={"Content-Type": "application/json"})
    use(transport)
    code, out = cli("sources", "fetch", "10.1234/closed")
    assert code == 1 and out["error"]["code"] == "NOT_OPEN_ACCESS"
    assert "is not open access" in out["error"]["message"]
    assert "abstract only" in out["error"]["fix"] and "brutal-scholar ingest" in out["error"]["fix"]
    assert len(transport.requests) == 1                               # the lookup only; no PDF was asked for
    assert not paths.papers.exists() or not any(paths.papers.iterdir())


def test_fetch_of_an_open_access_work_without_a_pdf_link_says_so_with_its_landing_page(cli, use, paths):
    transport = replay()
    transport.add(_openalex_url("10.1234/nolink"), headers={"Content-Type": "application/json"},
                  body=json.dumps(_oa_work("10.1234/nolink", title="An Open Paper Without a PDF Link", is_oa=True)))
    use(transport)
    code, out = cli("sources", "fetch", "10.1234/nolink")
    assert code == 1 and out["error"]["code"] == "NO_PDF_LINK"
    assert "is open access" in out["error"]["message"] and "no source gives a direct PDF link" in out["error"]["message"]
    assert "Open the landing page: https://example.org/landing" in out["error"]["fix"]
    assert "abstract only" in out["error"]["fix"]
    assert len(transport.requests) == 1                               # the lookup only; no PDF was asked for
    with pytest.raises(BSError) as raised:
        discover.fetch("10.1234/nolink", paths=paths, transport=transport)
    assert raised.value.code == "NO_PDF_LINK" and raised.value.exit_code == 1
    assert not isinstance(raised.value, discover.NotOpenAccess)       # a closed work is the other code


def test_fetch_of_an_oa_link_that_serves_a_web_page_is_not_fetched(cli, use, paths):
    transport = replay()
    transport.add(_openalex_url("10.1234/open"), headers={"Content-Type": "application/json"},
                  body=json.dumps(_oa_work("10.1234/open", title="An Open Paper", is_oa=True,
                                           pdf_url="https://example.org/open.pdf")))
    _serve_pdf(transport, "https://example.org/open.pdf", b"<html>a landing page</html>", ctype="application/pdf")
    use(transport)
    code, out = cli("sources", "fetch", "10.1234/open")
    assert code == 0 and out["data"]["fetched"] is False and "did not give a PDF" in out["data"]["reason"]
    assert any("abstract only" in w for w in out["warnings"])


def test_fetch_when_the_pdf_host_refuses_is_deferred(cli, use, tmp_path):
    transport = replay()
    _serve_pdf(transport, ATTENTION_PDF, b"Too many", status=429, ctype="text/plain")
    use(transport)
    code, out = cli("sources", "fetch", "1706.03762")
    assert code == 0 and out["data"]["fetched"] is False
    assert out["data"]["deferred"] == [{"source": "arxiv", "step": "the PDF", "reason": "rate limited"}]


@pytest.mark.parametrize("doi, key", [("10.1234/../../evil", "doi-10-1234-evil"),
                                      ("10.1234/..\\..\\evil2", "doi-10-1234-evil2")])
def test_a_hostile_doi_never_becomes_a_path(cli, use, paths, tmp_path, doi, key):
    """The lead's path rule: a DOI with .. or a backslash is only ever a slug inside papers/."""
    pdf_url = "https://example.org/evil.pdf"
    transport = replay()
    transport.add(_openalex_url(doi), headers={"Content-Type": "application/json"},
                  body=json.dumps(_oa_work(doi, title="Evil", is_oa=True, pdf_url=pdf_url)))
    _serve_pdf(transport, pdf_url, make_pdf(tmp_path / "gen.pdf", title="Evil"))
    use(transport)
    code, out = cli("sources", "fetch", doi)
    assert code == 0 and out["data"]["fetched"] is True and out["data"]["key"] == key
    written = sorted(p.name for p in paths.papers.iterdir())
    assert written == [f"{key}.json", f"{key}.md", f"{key}.pdf"]
    outside = [p for p in tmp_path.rglob("*evil*") if paths.papers not in p.parents]
    assert outside == []


@pytest.mark.parametrize("bad", ["../x", "a/b", "x\\y", "Upper", "", ".hidden", "a" * 60])
def test_paper_file_refuses_a_key_that_is_not_a_plain_name(paths, bad):
    with pytest.raises(BSError):
        discover.paper_file(paths, bad, "pdf")
    with pytest.raises(BSError):
        discover.paper_file(paths, "arxiv-1706-03762", "exe")


def test_paper_keys_are_short_and_safe():
    long_doi = "10.1000/" + "x" * 200
    for ids in (Ids(arxiv="hep-th/9711200"), Ids(doi=long_doi), Ids(openalex="W1"), Ids(doi="10.1/A B")):
        key = discover.paper_key(ids)
        assert discover._KEY_SHAPE.match(key) and len(key) <= 48
    assert discover.paper_key(Ids(doi=long_doi), salt="doi:x") != discover.paper_key(Ids(doi=long_doi))


def test_a_refused_link_is_never_sent(cli, use, monkeypatch):
    transport = replay()
    transport.add(_openalex_url("10.1234/file"), headers={"Content-Type": "application/json"},
                  body=json.dumps(_oa_work("10.1234/file", title="Local", is_oa=True, pdf_url="file:///etc/passwd")))

    class Guard(ReplayTransport):
        def get(self, url, *, accept="application/json", purpose=""):
            from brutal_scholar.http import refusal
            why = refusal(url)
            if why:
                return HttpResponse(url=url, accept=accept, error=f"refused: {why}")
            return transport.get(url, accept=accept, purpose=purpose)
    use(Guard())
    code, out = cli("sources", "fetch", "10.1234/file")
    assert code == 0 and out["data"]["fetched"] is False and "not sent" in out["data"]["reason"]
    assert not any(r["url"].startswith("file:") for r in transport.requests)


# --------------------------------------------------------------------------- budget


def test_budget_reports_pacing_the_openalex_budget_and_resting_hosts(cli, paths):
    import time
    from brutal_scholar.fsutil import write_json_atomic
    write_json_atomic(paths.http_state, {"schema": 1, "hosts": {
        "api.core.ac.uk": {"cooloff_until": time.time() + 120, "cooloff_reason": "rate limited"}}})
    code, out = cli("sources", "budget")
    assert code == 0
    rows = {r["source"]: r for r in out["data"]["sources"]}
    assert set(rows) == {"openalex", "arxiv", "crossref", "core", "dblp"}
    assert rows["openalex"]["daily_searches_left"] == 80 and rows["arxiv"]["daily_searches_left"] is None
    assert rows["dblp"]["seconds_between_requests"] == 10.0 and rows["dblp"]["default"] is False
    assert 0 < rows["core"]["resting_seconds"] <= 120 and rows["core"]["resting_because"] == "rate limited"
    assert out["data"]["openalex"]["daily_cap"] == 80
    assert not paths.outbound_log.exists()                          # nothing was sent
