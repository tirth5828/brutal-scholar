"""The review folder's outbound.jsonl holds every request sent for that review, not only the integrity scan's.

Regression (dry run, 2026-12-13): the review folder's log held only the integrity scan's
requests; the prior-work and head-to-head lookups tagged for the review went only to the
data folder's logs/outbound.jsonl. Both logs now get them; the data folder's is unchanged.
"""
import email.message
import json
from pathlib import Path

import pytest

from rvkit import SOURCE_FIXTURES, draft_pdf


class _Answer:
    def __init__(self, url, body=b'{"results": []}'):
        self.status, self._url, self._body = 200, url, body
        self.headers = email.message.Message()
        self.headers["Content-Type"] = "application/json"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._body


class _Opener:
    """Stands in for urllib's opener: every request gets an empty JSON answer. Nothing leaves the machine."""

    def __init__(self):
        self.urls = []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        return _Answer(request.full_url)


@pytest.fixture
def http(monkeypatch):
    """Every `sources` command in the test goes through a real HttpTransport over a fake opener."""
    from brutal_scholar import discover
    from brutal_scholar.http import HttpTransport
    opener = _Opener()
    clock = [1_796_385_600.0]

    def _sleep(s):
        clock[0] += s
    monkeypatch.setattr(discover, "transport_for", lambda paths, config: HttpTransport(
        paths, config=config, opener=opener, clock=lambda: clock[0], sleep=_sleep, max_attempts=1))
    return opener


def _lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _review(cli, drafts, name="paper.pdf"):
    code, out = cli("review", "start", "--draft", draft_pdf(drafts / name), "--venue", "iclr", "--year", 2026)
    assert code == 0, out
    return Path(out["data"]["dir"]), out["data"]


def test_status_and_start_name_the_reviews_purpose_tag(cli, drafts):
    rdir, started = _review(cli, drafts)
    tag = "review-" + started["id"].replace("/", "-")
    assert started["purpose_tag"] == tag and tag == f"review-paper-pdf-{rdir.name}"
    code, out = cli("review", "status", str(rdir))
    assert code == 0 and out["data"]["purpose_tag"] == tag


def test_a_purpose_tag_names_its_review_folder_and_nothing_else(cli, drafts, paths):
    from brutal_scholar.review import folder_for_tag
    rdir, started = _review(cli, drafts)
    second, again = _review(cli, drafts)                       # the same day: <date>-2
    assert second.name.endswith("-2")
    assert folder_for_tag(paths, started["purpose_tag"]) == rdir.resolve()
    assert folder_for_tag(paths, again["purpose_tag"]) == second.resolve()
    for tag in ("", "idea-0007", "venue-intel", "review-r1", f"review-{rdir.name}", "review-paper-pdf-2001-01-01",
                f"review-..-paper-pdf-{rdir.name}", f"review-paper-pdf/{rdir.name}", f"review-PAPER-PDF-{rdir.name}",
                f"review-paper-pdf-{rdir.name} | openalex: work by DOI"):
        assert folder_for_tag(paths, tag) is None, tag


def test_sources_calls_tagged_for_a_review_land_in_its_folder_and_in_the_data_folder(cli, drafts, paths, http):
    rdir, started = _review(cli, drafts)
    tag = started["purpose_tag"]
    for argv in (("get", "1706.03762"), ("search", "graph oversmoothing", "--source", "openalex", "-k", "3"),
                 ("refs", "W2626778328", "-k", "3")):
        code, out = cli("sources", *argv, "--purpose", tag)
        assert code == 0, out
    here = _lines(rdir / "outbound.jsonl")
    data = _lines(paths.outbound_log)
    assert here and len(here) == len(http.urls)
    assert all(e["purpose"].startswith(f"{tag} | ") for e in here)
    assert [e["url"] for e in here] == http.urls
    assert [e["url"] for e in data] == http.urls                   # the data folder's log is as it was
    assert all(e["purpose"].startswith(f"{tag} | ") for e in data)
    assert {"at", "url", "purpose", "status", "from_cache"} <= set(here[0])


def test_a_call_for_another_purpose_stays_out_of_the_review_folder(cli, drafts, paths, http):
    rdir, started = _review(cli, drafts)
    for purpose in ("idea-0007", "venue-intel", "review-2026-12-13", ""):
        code, _ = cli("sources", "get", "1706.03762", "--purpose", purpose)
        assert code == 0
    assert not (rdir / "outbound.jsonl").exists()
    assert len(_lines(paths.outbound_log)) == len(http.urls) > 0


def test_a_cached_answer_is_logged_in_the_review_folder_as_from_cache(cli, drafts, paths, http):
    rdir, started = _review(cli, drafts)
    cli("sources", "get", "1706.03762", "--purpose", started["purpose_tag"])
    sent = len(http.urls)
    cli("sources", "get", "1706.03762", "--purpose", started["purpose_tag"])
    here = _lines(rdir / "outbound.jsonl")
    assert len(http.urls) == sent                                   # the second time nothing was sent
    assert [e["from_cache"] for e in here] == [False] * sent + [True] * sent
    assert len(_lines(paths.outbound_log)) == sent                  # the data folder logs only what left


def test_the_integrity_scan_tags_its_own_requests_with_the_review(cli, drafts, paths, replay):
    """So the data folder's log, too, says which review the scan's lookups served."""
    from brutal_scholar import integrity
    from brutal_scholar.config import Config
    from rvkit import latex_project
    main = latex_project(drafts / "proj", bib="@article{lecun2015deep,\n  title = {Deep learning},\n"
                         "  author = {LeCun, Yann},\n  year = {2015},\n  doi = {10.1038/nature14539}\n}\n",
                         cite=r"\cite{lecun2015deep}")
    code, out = cli("review", "start", "--draft", main, "--venue", "iclr", "--year", 2026)
    rdir, tag = Path(out["data"]["dir"]), out["data"]["purpose_tag"]
    integrity.scan(paths, rdir, config=Config(), transport=replay)
    here = _lines(rdir / "outbound.jsonl")
    assert replay.requests and all(r["purpose"].startswith(f"{tag} | ") for r in replay.requests)
    assert len(here) == len(replay.requests) and all(e["purpose"].startswith(f"{tag} | ") for e in here)
