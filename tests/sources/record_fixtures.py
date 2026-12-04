"""Record live answers from arXiv, OpenAlex and Crossref as test fixtures.

RUN BY HAND ONLY. pytest never collects or imports this file, and the unit tests
never touch the network: they replay what this script saved under fixtures/.

    cd brutal-scholar
    env -u OPENALEX_API_KEY -u OPENAI_API_KEY -u GEMINI_API_KEY -u CLICKUP_TOKEN PYTHONUTF8=1 \
        <python> tests/sources/record_fixtures.py            # what would be sent (nothing leaves)
        <python> tests/sources/record_fixtures.py --go       # send

Rules it keeps (they are the limits agreed for this recording):

* anonymous: only a User-Agent and an Accept header are sent. No key, email,
  cookie or proxy; nothing is read from the environment. The recorder names
  itself with a generic User-Agent (RECORDER_UA) rather than the shipped one,
  which carries the project's repository address: a recording run is one
  person's machine, and it tells the sources nothing about whose;
* three hosts only: export.arxiv.org (at most 6 requests, 3.1 s apart),
  api.openalex.org (at most 8), api.crossref.org (at most 8, 2 s apart);
* at most 25 requests in total, counted across every run by the outbound log in
  tests/sources/.record-state/ (git-ignored). A URL already recorded is not sent again;
* one attempt per request, and a source is dropped for good at its first 429,
  403 or bot-check page. What came back is still saved, as a fixture of the failure.

Subjects are well-known public papers.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugins" / "brutal-scholar" / "python" / "src"))

from brutal_scholar.config import Config                                  # noqa: E402
from brutal_scholar.fsutil import read_json, read_jsonl, write_json_atomic  # noqa: E402
from brutal_scholar.http import (HttpResponse, HttpTransport, RecordingTransport, classify,  # noqa: E402
                                 host_of)
from brutal_scholar.paths import DataPaths                                # noqa: E402
from brutal_scholar.sources import Sources                                # noqa: E402
from brutal_scholar.sources import arxiv as arxiv_mod                     # noqa: E402
from brutal_scholar.sources import openalex as openalex_mod               # noqa: E402

FIXTURES = HERE / "fixtures"
STATE = HERE / ".record-state"
CAPS = {"export.arxiv.org": 6, "api.openalex.org": 8, "api.crossref.org": 8}
TOTAL = 25
STOP_ON = ("rate_limited", "blocked", "needs_auth_or_forbidden")

BERT = "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
NO_SUCH_DOI = "10.9999/no-such-doi-fixture-0001"
RECORDER_UA = "metadata-fixture-recorder/0.1"
NO_SUCH_TITLE = "Tracking Zebra Migration with Satellite Collars and Bakery Sourdough Starters"


class Capped:
    """Refuses anything over the caps, and drops a host at its first refusal."""

    def __init__(self, inner, paths: DataPaths, send: bool):
        self.inner, self.paths, self.send = inner, paths, send
        self.stopped_file = paths.root / "stopped.json"
        self.planned: list[str] = []

    def _sent(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for line in read_jsonl(self.paths.outbound_log):
            counts[line["host"]] = counts.get(line["host"], 0) + 1
        return counts

    def get(self, url, *, accept="application/json", purpose=""):
        host = host_of(url)
        stopped = read_json(self.stopped_file, default={}) or {}
        sent = self._sent()
        if host not in CAPS:
            return HttpResponse(url=url, accept=accept, error=f"refused: {host} is not a recording host")
        if host in stopped:
            return HttpResponse(url=url, accept=accept, error=f"refused: {host} stopped ({stopped[host]})")
        if not self.send:
            self.planned.append(url)
            return HttpResponse(url=url, accept=accept, error="refused: dry run")
        cached = self.inner.inner._cache_get(url, accept, self.inner.inner.cache_ttl)
        if cached is None and (sent.get(host, 0) >= CAPS[host] or sum(sent.values()) >= TOTAL):
            return HttpResponse(url=url, accept=accept, error=f"refused: cap reached for {host}")
        response = self.inner.get(url, accept=accept, purpose=purpose)
        outcome, reason = classify(response, accept)
        rate = {k: v for k, v in response.headers.items() if "rate" in k.lower() or "retry" in k.lower()}
        print(f"  {response.status} {outcome:<12} {len(response.body):>7} B  cache={response.from_cache}  {url[:110]}")
        if rate:
            print(f"      {rate}")
        if outcome in STOP_ON and not response.from_cache:
            stopped[host] = f"{response.status} {outcome} {reason or ''}".strip()
            write_json_atomic(self.stopped_file, stopped)
            print(f"  STOP {host}: {stopped[host]}")
        return response

    def budget_left(self, host):
        return self.inner.budget_left(host)


def show(label: str, lookup) -> None:
    works = getattr(lookup, "works", [])
    first = works[0] if works else None
    print(f"{label}: {lookup.status} {lookup.reason} n={len(works)}"
          + (f" | {first.title[:60]!r} {first.year} {first.venue!r} ids={first.to_dict()['ids']}"
             f" authors={len(first.authors)} abstract={len(first.abstract or '')}" if first else ""))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--go", action="store_true", help="send the requests (default: list them, send nothing)")
    args = ap.parse_args()

    paths = DataPaths(STATE).ensure()
    real = HttpTransport(paths, config=Config(), max_attempts=1, user_agent=RECORDER_UA)
    print("User-Agent:", real.user_agent)
    capped = Capped(RecordingTransport(real, FIXTURES), paths, args.go)
    s = Sources(capped)

    print("arXiv")
    show("by_id 1706.03762", s.arxiv.by_id("1706.03762"))
    show("by_id hep-th/9711200", s.arxiv.by_id("hep-th/9711200"))
    show("title Attention", s.arxiv.search_title("Attention Is All You Need"))
    show("title BERT", s.arxiv.search_title(BERT))
    for key, lk in s.arxiv.by_ids(["1810.04805", "2005.11401"]).items():
        show(f"by_ids {key}", lk)
    bad = capped.get(f"{arxiv_mod.API}?id_list=not-an-id", accept=arxiv_mod.ACCEPT, purpose="arxiv: malformed ID")
    print("malformed id ->", arxiv_mod.parse_feed(bad.body) if bad.body else bad.error)

    print("OpenAlex")
    bert = s.openalex.by_doi("10.18653/v1/N19-1423")
    show("by_doi BERT", bert)
    show("by_doi arXiv DOI", s.openalex.by_doi("10.48550/arXiv.1706.03762"))
    if bert.work and bert.work.ids.openalex:
        show("by_id", s.openalex.by_id(bert.work.ids.openalex))
    show("search Attention", s.openalex.search("Attention Is All You Need"))
    show("search no such title", s.openalex.search(NO_SUCH_TITLE))
    show("by_doi missing", s.openalex.by_doi(NO_SUCH_DOI))
    # One filter query, to see what a title filter costs next to a search ($0.0001 against $0.001).
    words = "BERT Pre training of Deep Bidirectional Transformers for Language Understanding".replace(" ", "%20")
    flt = capped.get(f"{openalex_mod.BASE}/works?filter=title.search:{words}&per_page=5&select={openalex_mod.SELECT}",
                     purpose="openalex: title filter")
    data = flt.json() or {}
    print("title filter ->", [(r.get("title") or "")[:50] for r in (data.get("results") or [])][:3], data.get("meta"))
    print("budget left:", capped.budget_left("api.openalex.org"), real.budget_report())

    print("Crossref")
    show("by_doi BERT", s.crossref.by_doi("10.18653/v1/N19-1423"))
    show("by_doi Nature", s.crossref.by_doi("10.1038/nature14539"))
    show("search", s.crossref.search("Attention Is All You Need Vaswani 2017"))
    show("by_doi missing", s.crossref.by_doi(NO_SUCH_DOI))

    if not args.go:
        print(f"\nDRY RUN: {len(capped.planned)} requests would be sent (the by-ID follow-up adds one):")
        for u in capped.planned:
            print("  ", u[:150])
    sent = capped._sent()
    print("\nrequests sent so far, all runs:", sent, "total", sum(sent.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
