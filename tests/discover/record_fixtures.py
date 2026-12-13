"""Record live answers from dblp SPARQL, CORE, and the topic, reference and citing searches.

RUN BY HAND ONLY. pytest never collects or imports this file; the tests replay what
it saved under fixtures/.

    cd brutal-scholar
    <python> -I tests/discover/record_fixtures.py --state <a temp folder>          # list what would be sent
    <python> -I tests/discover/record_fixtures.py --state <a temp folder> --go     # send

The limits it keeps (agreed for workstream A, 2026-12-13):

* anonymous: it goes through `RecordingTransport` over `HttpTransport`, which sends a
  User-Agent and an Accept header and nothing else, and reads nothing from the
  environment. Key-like variables are also dropped from this process first
  (`hygiene.scrub`). The recorder names itself with a generic User-Agent;
* at most 15 live requests in all, counted across runs by the outbound log in the
  `--state` folder; per host: sparql.dblp.org 3, api.core.ac.uk 2, api.openalex.org 4,
  export.arxiv.org 2, api.crossref.org 2. A URL already answered is not sent again;
* one attempt per request; a host is dropped for good at its first 429, 403 or bot check;
* fixture files get short names (Windows long paths are off), and CORE's inline full
  texts are removed from its answer before it is saved: tests need the metadata only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugins" / "brutal-scholar" / "python" / "src"))

from brutal_scholar.hygiene import scrub                                     # noqa: E402

scrub()

from brutal_scholar import discover                                          # noqa: E402
from brutal_scholar.config import Config                                     # noqa: E402
from brutal_scholar.fsutil import read_json, read_jsonl, write_json_atomic   # noqa: E402
from brutal_scholar.http import HttpResponse, HttpTransport, RecordingTransport, classify, host_of  # noqa: E402
from brutal_scholar.paths import DataPaths                                   # noqa: E402

FIXTURES = HERE / "fixtures"
CAPS = {"sparql.dblp.org": 3, "api.core.ac.uk": 2, "api.openalex.org": 4, "export.arxiv.org": 2,
        "api.crossref.org": 2}
TOTAL = 15
STOP_ON = ("rate_limited", "blocked", "needs_auth_or_forbidden")
RECORDER_UA = "metadata-fixture-recorder/0.1"
TOPIC = "retrieval augmented generation"
DBLP_TITLE = "graph neural network oversmoothing"
ATTENTION_W = "W2626778328"          # "Attention Is All You Need" at OpenAlex (tests/sources/fixtures)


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
        real = self.inner.inner
        cached = real._cache_get(url, accept, real.cache_ttl)
        if cached is None and (sent.get(host, 0) >= CAPS[host] or sum(sent.values()) >= TOTAL):
            return HttpResponse(url=url, accept=accept, error=f"refused: cap reached for {host}")
        response = self.inner.get(url, accept=accept, purpose=purpose)
        outcome, reason = classify(response, accept)
        print(f"  {response.status} {outcome:<12} {len(response.body):>7} B  cache={response.from_cache}  {url[:100]}")
        if outcome in STOP_ON and not response.from_cache:
            stopped[host] = f"{response.status} {outcome} {reason or ''}".strip()
            write_json_atomic(self.stopped_file, stopped)
            print(f"  STOP {host}: {stopped[host]}")
        return response

    def budget_left(self, host):
        return self.inner.budget_left(host)

    def cooloff(self, host):
        return self.inner.cooloff(host)


def _trim_core(rec: dict) -> dict:
    try:
        body = json.loads(rec.get("body") or "")
    except ValueError:
        return rec
    for hit in body.get("results") or []:
        if isinstance(hit, dict) and "fullText" in hit:
            hit["fullText"] = None
    rec["body"] = json.dumps(body, ensure_ascii=False)
    rec["note"] = "fullText removed from every hit by the recorder"
    return rec


def keep(recording: RecordingTransport, start: int, label: str) -> None:
    """Move what this step recorded to fixtures/<label>[-n].json."""
    for n, path in enumerate(recording.saved[start:]):
        rec = read_json(path, default=None)
        if not isinstance(rec, dict):
            continue
        if host_of(rec.get("url", "")) == "api.core.ac.uk":
            rec = _trim_core(rec)
        target = FIXTURES / (f"{label}.json" if n == 0 else f"{label}-{n + 1}.json")
        write_json_atomic(target, rec)
        path.unlink()
        print(f"  saved {target.name}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", required=True, help="a throwaway folder for pacing, cache and the request ledger")
    ap.add_argument("--go", action="store_true", help="send the requests (default: list them, send nothing)")
    ap.add_argument("--only", default="", help="comma-separated step labels to run (default: all)")
    args = ap.parse_args()
    only = {x.strip() for x in args.only.split(",") if x.strip()}

    paths = DataPaths(Path(args.state).resolve()).ensure()
    real = HttpTransport(paths, config=Config(), max_attempts=1, user_agent=RECORDER_UA)
    recording = RecordingTransport(real, paths.root / "raw")
    capped = Capped(recording, paths, args.go)
    clients = discover.Clients(capped)
    print("User-Agent:", real.user_agent)

    def step(label: str, fn) -> None:
        if only and label not in only:
            return
        start = len(recording.saved)
        result = fn()
        works = getattr(result, "works", None) or []
        print(f"{label}: {result.status} {result.reason} {len(works)} records")
        for w in works[:3]:
            print(f"    {w.title[:70]!r} {w.year} ids={w.to_dict()['ids']} authors={[a.name for a in w.authors][:3]}")
        keep(recording, start, label)

    step("dblp-venue", lambda: clients.dblp.venue_year_lookup("iclr", 2024, 5))
    step("dblp-title", lambda: clients.dblp.title_lookup(DBLP_TITLE, 5))
    step("core-rag", lambda: clients.core.search(TOPIC, 5))
    step("oa-rag", lambda: clients.openalex.topic_search(TOPIC, 5))
    step("arxiv-rag", lambda: clients.arxiv.search(TOPIC, 5))
    step("cr-rag", lambda: discover.crossref_topic(capped, TOPIC, 5))
    step("oa-refs", lambda: clients.openalex.references(ATTENTION_W, 5))
    step("oa-cites", lambda: clients.openalex.citing(ATTENTION_W, 5))

    if not args.go:
        print(f"\nDRY RUN: {len(capped.planned)} requests would be sent:")
        for u in capped.planned:
            print("  ", u[:160])
    sent = capped._sent()
    print("\nrequests sent so far, all runs:", sent, "total", sum(sent.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
