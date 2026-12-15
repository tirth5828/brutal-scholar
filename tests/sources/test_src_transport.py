"""The transport: anonymous, paced across processes, retrying, cached, budgeted and logged."""
import http.server
import json
import os
import socketserver
import subprocess
import sys
import threading
from pathlib import Path
import time
import urllib.error

import pytest
from srckit import PROXY, SECRET, T0, FakeClock, FakeOpener

from brutal_scholar import __version__
from brutal_scholar.config import Config
from brutal_scholar.fsutil import read_jsonl
from brutal_scholar.http import (OPENALEX_HOST, UNLIMITED, HttpResponse, HttpTransport, RecordingTransport,
                                 ReplayTransport, UnknownRequest, classify, refusal, retry_after_seconds)

JSON = {"Content-Type": "application/json"}
ARXIV = "https://export.arxiv.org/api/query?id_list=1706.03762"
OA_SEARCH = "https://api.openalex.org/works?search=attention&per_page=5"


def ok(body=b'{"ok": true}', **headers):
    return (200, {**JSON, **headers}, body)


# --------------------------------------------------------------------------- anonymity


def test_only_user_agent_and_accept_are_sent(make_transport):
    opener = FakeOpener(ok())
    make_transport(opener).get(ARXIV, accept="application/atom+xml", purpose="test")
    sent = dict(opener.requests[0].header_items())
    from brutal_scholar.contracts import USER_AGENT
    assert sent == {"User-agent": USER_AGENT.format(version=__version__), "Accept": "application/atom+xml"}
    # The User-Agent names the tool and its public page: no person, account or email.
    assert sent["User-agent"] == f"brutal-scholar/{__version__} (+https://github.com/tirth5828/brutal-scholar)"
    assert opener.requests[0].get_method() == "GET"
    assert opener.requests[0].data is None


def test_planted_key_and_proxy_are_never_read_or_sent(planted_env, paths, clock):
    opener = FakeOpener(ok(), (429, {"Retry-After": "1"}, b""), ok())
    t = HttpTransport(paths, config=Config(), clock=clock, sleep=clock.sleep, opener=opener)
    t.get(ARXIV)
    t.get(OA_SEARCH)
    t.budget_left(OPENALEX_HOST)
    assert planted_env.touched == []
    for request in opener.requests:
        everything = request.full_url + repr(request.header_items())
        assert SECRET not in everything and PROXY not in everything
    on_disk = "".join(p.read_text(encoding="utf-8") for p in paths.root.rglob("*") if p.is_file())
    assert SECRET not in on_disk and PROXY not in on_disk


def _any_url(url, *, resolve=True):
    """These tests reach a server on this machine (or a reserved address) on purpose. The
    public-address guard that would refuse them is tested in tests/discover/test_disc_guard.py."""
    return None


class _Echo(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        type(self).seen.append((self.path, dict(self.headers.items())))
        body = b'{"hello": "loopback"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_real_urllib_path_ignores_proxy_variables_and_sends_no_secret(planted_env, paths):
    """A real request, to a server on this machine: the planted proxy would break it if it were used."""
    _Echo.seen = []
    server = socketserver.TCPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        t = HttpTransport(paths, config=Config(), timeout=10, max_attempts=1, url_guard=_any_url)
        r = t.get(f"http://127.0.0.1:{server.server_address[1]}/works/W1?select=id", purpose="loopback")
    finally:
        server.shutdown()
        server.server_close()
    assert r.status == 200 and r.json() == {"hello": "loopback"} and not r.error
    assert planted_env.touched == []
    path, headers = _Echo.seen[0]
    assert set(headers) == {"Accept-Encoding", "Host", "User-Agent", "Accept", "Connection"}
    assert headers["User-Agent"].startswith("brutal-scholar/") and "@" not in headers["User-Agent"]
    assert SECRET not in json.dumps(_Echo.seen)


class _Redirecting(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        type(self).seen.append(self.path)
        port = self.server.server_address[1]
        target = {"/good": f"http://127.0.0.1:{port}/landed",
                  "/to-ftp": "ftp://127.0.0.1/secret",
                  "/to-key": f"http://127.0.0.1:{port}/landed?api_key=abc"}.get(self.path)
        if target:
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b'{"landed": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_redirects_are_followed_but_never_to_another_scheme_or_a_url_with_a_key(paths):
    _Redirecting.seen = []
    server = socketserver.TCPServer(("127.0.0.1", 0), _Redirecting)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        t = HttpTransport(paths, timeout=10, max_attempts=1, sleep=lambda s: None, url_guard=_any_url)
        good = t.get(base + "/good")
        ftp = t.get(base + "/to-ftp")
        key = t.get(base + "/to-key")
    finally:
        server.shutdown()
        server.server_close()
    assert good.status == 200 and good.json() == {"landed": True} and good.url == base + "/landed"
    assert ftp.status == 302 and key.status == 302
    assert _Redirecting.seen == ["/good", "/landed", "/to-ftp", "/to-key"]     # the refused targets were never asked


_WORKER = """
import sys, json
from pathlib import Path
from brutal_scholar.http import _Lock, _load_state
from brutal_scholar.fsutil import write_json_atomic
state = Path(sys.argv[1])
for _ in range(40):
    with _Lock(state):
        s = _load_state(state)
        s["count"] = s.get("count", 0) + 1
        write_json_atomic(state, s)
"""


def test_the_state_lock_excludes_other_processes(paths):
    """Four real processes each add 40 to a counter in the state file. Without the lock, updates are lost."""
    import brutal_scholar
    src = str(Path(brutal_scholar.__file__).resolve().parents[1])
    procs = [subprocess.Popen([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {src!r})\n" + _WORKER,
                               str(paths.http_state)]) for _ in range(4)]
    assert [p.wait(timeout=120) for p in procs] == [0, 0, 0, 0]
    assert json.loads(paths.http_state.read_text(encoding="utf-8"))["count"] == 160
    assert not Path(str(paths.http_state) + ".lock").exists()


def test_the_real_opener_has_no_proxy_handler(paths):
    import urllib.request
    t = HttpTransport(paths)
    assert not [h for h in t._opener.handlers if isinstance(h, urllib.request.ProxyHandler)]


@pytest.mark.parametrize("url", [
    "https://api.openalex.org/works?search=x&api_key=abc",
    "https://api.crossref.org/works?query=x&mailto=someone@example.org",
    "https://user:pw@api.crossref.org/works/10.1/x",
    "file:///C:/Users/someone/secret.txt",
    "ftp://example.org/x",
])
def test_a_url_with_a_credential_or_another_scheme_is_refused(make_transport, paths, url):
    opener = FakeOpener(ok())
    r = make_transport(opener).get(url)
    assert r.status == 0 and r.error.startswith("refused:")
    assert classify(r)[0] == "refused"
    assert opener.requests == [] and not paths.outbound_log.exists()
    assert refusal(url)


def test_offline_config_sends_nothing(make_transport, paths):
    opener = FakeOpener(ok())
    r = make_transport(opener, config=Config(offline=True)).get(ARXIV)
    assert r.status == 0 and classify(r)[0] == "offline"
    assert opener.requests == [] and not paths.outbound_log.exists()


# --------------------------------------------------------------------------- pacing


def test_pacing_holds_across_two_transports_sharing_a_state_file(make_transport, clock, paths):
    first, second = FakeOpener(ok()), FakeOpener(ok())
    make_transport(first).get(ARXIV + "&a=1")
    assert clock.slept == []                                  # nothing to wait for the first time
    make_transport(second).get(ARXIV + "&a=2")                # a different "process"
    assert clock.slept == [pytest.approx(3.1)]
    assert json.loads(paths.http_state.read_text(encoding="utf-8"))["hosts"]["arxiv.org"]["next"] == \
        pytest.approx(T0 + 6.2)


def test_five_runs_in_a_row_keep_arxiv_to_one_request_per_3_1_seconds(paths):
    clock = FakeClock()
    starts = []

    class Stamping(FakeOpener):
        def open(self, request, timeout=None):
            starts.append(clock.now)
            return super().open(request, timeout)

    for i in range(5):                                        # five separate command runs
        t = HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=Stamping(ok()))
        t.get(f"https://export.arxiv.org/api/query?id_list=2301.0000{i}")
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert len(starts) == 5 and all(g >= 3.1 - 1e-6 for g in gaps)


class _Stamping(FakeOpener):
    """A FakeOpener that notes who sent what, and when, on a shared fake clock."""

    def __init__(self, name, clock, sent, *answers):
        super().__init__(*answers)
        self.name, self.clock, self.sent = name, clock, sent

    def open(self, request, timeout=None):
        self.sent.append((self.name, self.clock.now))
        return super().open(request, timeout)


def _two_processes(paths, a_answers):
    """Transports a and b on one data folder and one fake clock. While b waits for its booked
    slot, a (another process) runs a whole request whose answers are `a_answers`."""
    clock, sent = FakeClock(), []
    a = HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=_Stamping("a", clock, sent, *a_answers))
    during = []

    def b_sleep(seconds):
        if not during:
            during.append(a.get(ARXIV + "&from=a"))
        clock.sleep(seconds)

    b = HttpTransport(paths, clock=clock, sleep=b_sleep, opener=_Stamping("b", clock, sent, ok()))
    HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=FakeOpener(ok())).get(ARXIV + "&first=1")
    return clock, sent, a, b, during


def test_a_cooloff_set_by_another_process_stops_a_request_already_waiting_for_its_slot(paths):
    """The dry run of 2026-12-13 ran several commands at once on one data folder. A command that had
    booked its arXiv slot used to send at that slot even after another one put arXiv to rest."""
    clock, sent, a, b, during = _two_processes(paths, [(429, {}, b"slow down")])
    r = b.get(ARXIV + "&from=b")
    assert [who for who, _ in sent] == ["a", "a", "a"], "b sent nothing while arXiv rested"
    assert during[0].status == 429 and a.cooloff("arxiv.org")[0] > 0
    assert r.status == 0 and classify(r)[0] == "cooling_off"


def test_a_retry_after_from_another_process_holds_a_request_already_waiting(paths):
    """Another process's request, booked before b's, is answered 429 with Retry-After: 30 while b
    waits for its slot. b must wait out those 30 s too, not send at the slot it booked."""
    clock, sent = FakeClock(), []
    other = HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=FakeOpener(ok()))
    other.get(ARXIV + "&first=1")
    answered = []

    def b_sleep(seconds):
        if not answered:                                      # the other process's answer arrives now
            refusal = HttpResponse(status=429, headers={"Retry-After": "30"}, url=ARXIV)
            other._after("export.arxiv.org", ARXIV, refusal, attempt=1, last=False)
            answered.append(clock.now)
        clock.sleep(seconds)

    b = HttpTransport(paths, clock=clock, sleep=b_sleep, opener=_Stamping("b", clock, sent, ok()))
    assert b.get(ARXIV + "&from=b").status == 200
    assert sent and sent[0][1] >= answered[0] + 30 - 1e-6


def test_a_lock_that_was_never_taken_is_never_removed(paths):
    """A transport that gave up waiting for the lock goes on without it, and must not then delete
    the lock another process still holds."""
    from brutal_scholar.http import _Lock
    lock = Path(str(paths.http_state) + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_bytes(b"")
    future = time.time() + 3600                             # fresh: never broken as stale
    os.utime(lock, (future, future))
    waiting = _Lock(paths.http_state, stale=0.0)
    waiting.patience = 0.05
    with waiting:
        assert not waiting.held
    assert lock.exists(), "the other process's lock is still there"


def test_hosts_are_paced_separately_and_arxiv_shares_one_pace(make_transport, clock):
    t = make_transport(FakeOpener(ok()))
    t.get(ARXIV)
    t.get("https://api.crossref.org/works/10.1%2Fx")           # another host: no wait
    t.get(OA_SEARCH)
    assert clock.slept == []
    t.get("https://arxiv.org/abs/1706.03762", accept="text/html")
    assert clock.slept == [pytest.approx(3.1)]                # arxiv.org waits for export.arxiv.org
    t.get("https://api.crossref.org/works/10.1%2Fy")
    assert clock.slept == [pytest.approx(3.1)]                # 3.1 s have passed: Crossref's 2 s are over
    t.get("https://api.crossref.org/works/10.1%2Fz")
    assert clock.slept[-1] == pytest.approx(2.0)
    t.get("https://example.org/a")
    t.get("https://example.org/b")
    assert clock.slept[-1] == pytest.approx(1.0)              # the default pace


def test_a_stale_lock_left_by_a_dead_process_is_broken(make_transport, paths):
    lock = paths.http_state.with_name(paths.http_state.name + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_bytes(b"")
    old = time.time() - 3600
    os.utime(lock, (old, old))
    assert make_transport(FakeOpener(ok())).get(ARXIV).status == 200
    assert not lock.exists()


def test_a_damaged_state_file_does_not_stop_a_request(make_transport, paths):
    paths.http_state.parent.mkdir(parents=True, exist_ok=True)
    paths.http_state.write_text("{not json", encoding="utf-8")
    assert make_transport(FakeOpener(ok())).get(ARXIV).status == 200


# --------------------------------------------------------------------------- retry


def test_a_429_with_retry_after_is_honoured_then_succeeds(make_transport, clock, paths):
    opener = FakeOpener((429, {"Retry-After": "7"}, b"slow down"), ok())
    r = make_transport(opener).get(ARXIV)
    assert r.status == 200 and len(opener.requests) == 2
    assert clock.slept == [pytest.approx(7.0)]
    assert [ln["status"] for ln in read_jsonl(paths.outbound_log)] == [429, 200]


def test_retry_after_is_clamped_to_60_seconds(make_transport, clock):
    opener = FakeOpener((429, {"Retry-After": "86400"}, b""), ok())
    assert make_transport(opener).get(ARXIV).status == 200
    assert clock.slept == [pytest.approx(60.0)]


def test_backoff_grows_and_stops_after_three_attempts_then_the_host_rests(make_transport, clock, paths):
    opener = FakeOpener((429, {}, b"slow down"))
    t = make_transport(opener)
    r = t.get("https://api.crossref.org/works/10.1%2Fx")
    assert r.status == 429 and len(opener.requests) == 3
    assert clock.slept == [pytest.approx(2.0), pytest.approx(4.0)]
    again = t.get("https://api.crossref.org/works/10.1%2Fother")
    assert again.status == 0 and classify(again)[0] == "cooling_off"
    assert len(opener.requests) == 3                          # resting: nothing was sent
    assert t.cooloff("api.crossref.org")[0] > 0
    clock.now += 301                                          # the rest is over
    assert t.cooloff("api.crossref.org") == (0.0, "")
    t.get("https://api.crossref.org/works/10.1%2Fother")
    assert len(opener.requests) > 3


# --------------------------------------------------------------------------- a server outage
# The dry run of 2026-12-14: OpenAlex answered 503 and 504 from 00:47 to 01:01 UTC. Each search
# was tried 3 times about 60 s apart (the 503s carried a Retry-After the transport waited out, up
# to its 60 s cap), so one search took over two minutes, and one that started after the 2-minute
# rest waited all over again. A 5xx now costs one quick retry, then the host rests for minutes and
# every later request to it, from any process, is deferred at once.

def test_a_5xx_gets_one_quick_retry_then_the_host_rests_for_minutes(make_transport, clock, paths):
    opener = FakeOpener((503, {}, b"down"), (504, {}, b"timeout"))
    t = make_transport(opener)
    r = t.get(OA_SEARCH)
    assert r.status == 504 and len(opener.requests) == 2
    assert clock.slept == [pytest.approx(3.0)]                # a few seconds, not minutes
    left, reason = t.cooloff(OPENALEX_HOST)
    assert reason == "server error" and left == pytest.approx(300.0)
    assert [ln["attempt"] for ln in read_jsonl(paths.outbound_log)] == [1, 2]


def test_a_5xx_that_clears_on_the_quick_retry_rests_nothing(make_transport, clock):
    opener = FakeOpener((502, {}, b"bad gateway"), ok())
    t = make_transport(opener)
    assert t.get(OA_SEARCH).status == 200 and clock.slept == [pytest.approx(3.0)]
    assert t.cooloff(OPENALEX_HOST) == (0.0, "")


def test_a_5xx_with_a_short_retry_after_waits_that_long_once(make_transport, clock):
    opener = FakeOpener((503, {"Retry-After": "4"}, b""), ok())
    assert make_transport(opener).get(OA_SEARCH).status == 200
    assert clock.slept == [pytest.approx(4.0)]


@pytest.mark.parametrize("asked, rest", [("60", 300.0), ("1800", 1800.0), ("86400", 3600.0)])
def test_a_5xx_with_a_long_retry_after_rests_the_host_without_waiting(make_transport, clock, asked, rest):
    """Retry-After is honoured by not asking again before it, not by holding the command."""
    opener = FakeOpener((503, {"Retry-After": asked}, b""), ok())
    t = make_transport(opener)
    r = t.get(OA_SEARCH)
    assert r.status == 503 and len(opener.requests) == 1 and clock.slept == []
    left, reason = t.cooloff(OPENALEX_HOST)
    assert reason == "server error" and left == pytest.approx(rest)


def test_a_plain_500_is_about_that_request_and_rests_nothing(make_transport, clock):
    opener = FakeOpener((500, {}, b"oops"))
    t = make_transport(opener)
    assert t.get(OA_SEARCH).status == 500 and len(opener.requests) == 1 and clock.slept == []
    assert t.cooloff(OPENALEX_HOST) == (0.0, "")


def test_a_429_after_a_5xx_keeps_the_429_rules(make_transport, clock):
    opener = FakeOpener((503, {}, b"down"), (429, {"Retry-After": "7"}, b""), ok())
    assert make_transport(opener).get(OA_SEARCH).status == 200
    assert clock.slept == [pytest.approx(3.0), pytest.approx(7.0)]


def test_an_outage_seen_by_one_process_defers_the_others_at_once(paths):
    """Two transports on one data folder, as two command runs: the second sends nothing and waits for
    nothing while OpenAlex rests, and asks again once the rest is over."""
    clock, sent = FakeClock(), []
    first = HttpTransport(paths, clock=clock, sleep=clock.sleep,
                          opener=_Stamping("first", clock, sent, (503, {}, b""), (503, {}, b"")))
    start = clock.now
    assert first.get(OA_SEARCH + "&q=1").status == 503
    assert clock.now - start < 10                             # the whole search: seconds
    second = HttpTransport(paths, clock=clock, sleep=clock.sleep, opener=_Stamping("second", clock, sent, ok()))
    for n in range(5):                                        # later searches in the window
        clock.now += 30
        r = second.get(f"https://api.openalex.org/works?search=q{n}&per_page=5")
        assert r.status == 0 and classify(r)[0] == "cooling_off" and "server error" in r.error
    assert [who for who, _ in sent] == ["first", "first"] and clock.slept == [pytest.approx(3.0)]
    clock.now = start + 3 + 300 + 1
    assert second.get(OA_SEARCH + "&q=2").status == 200 and sent[-1][0] == "second"


def test_a_request_waiting_for_its_slot_is_deferred_when_another_process_meets_an_outage(paths):
    clock, sent, a, b, during = _two_processes(paths, [(503, {}, b""), (503, {}, b"")])
    r = b.get(ARXIV + "&from=b")
    assert [who for who, _ in sent] == ["a", "a"], "b sent nothing while arXiv rested"
    assert during[0].status == 503 and a.cooloff("arxiv.org")[1] == "server error"
    assert r.status == 0 and classify(r)[0] == "cooling_off"


def test_a_network_failure_is_a_response_not_an_exception(make_transport, paths):
    opener = FakeOpener(urllib.error.URLError("getaddrinfo failed"))
    r = make_transport(opener).get(ARXIV)
    assert r.status == 0 and r.error.startswith("network: URLError")
    assert classify(r)[0] == "network_error"
    assert len(opener.requests) == 3
    lines = read_jsonl(paths.outbound_log)
    assert [ln["status"] for ln in lines] == [0, 0, 0] and [ln["attempt"] for ln in lines] == [1, 2, 3]


def test_the_test_suite_network_block_also_comes_back_as_a_response(paths):
    """With the real opener, conftest's socket guard raises inside urllib; the transport reports it."""
    clock = FakeClock()
    t = HttpTransport(paths, clock=clock, sleep=clock.sleep, timeout=2, max_attempts=1, url_guard=_any_url)
    r = t.get("http://192.0.2.1/api/query?id_list=1706.03762")    # RFC 5737: no name to look up, nothing answers
    assert r.status == 0 and r.error.startswith("network:")


def test_a_404_is_not_retried(make_transport):
    opener = FakeOpener((404, JSON, b"{}"))
    assert make_transport(opener).get("https://api.crossref.org/works/10.1%2Fnone").status == 404
    assert len(opener.requests) == 1


def test_a_block_page_is_not_retried_and_rests_the_host_for_an_hour(make_transport, clock):
    page = b"<html><title>Making sure you're not a bot!</title> anubis proof-of-work</html>"
    opener = FakeOpener((202, {"Content-Type": "text/html"}, page))
    t = make_transport(opener)
    r = t.get("https://dblp.org/search/publ/api?q=x&format=json")
    assert classify(r)[0] == "blocked" and len(opener.requests) == 1
    left, reason = t.cooloff("dblp.org")
    assert 3500 < left <= 3600 and reason == "blocked"
    assert t.get("https://dblp.org/search/publ/api?q=y&format=json").status == 0
    assert len(opener.requests) == 1


def test_retry_after_parses_seconds_and_dates():
    assert retry_after_seconds(HttpResponse(headers={"retry-after": "12"})) == 12.0
    when = retry_after_seconds(HttpResponse(headers={"Retry-After": "Fri, 04 Dec 2026 12:00:30 GMT"}), now=T0)
    assert when == pytest.approx(30.0)
    assert retry_after_seconds(HttpResponse(headers={"Retry-After": "soon"})) is None
    assert retry_after_seconds(HttpResponse()) is None


# --------------------------------------------------------------------------- cache and log


def test_a_cache_hit_makes_no_request_and_writes_no_outbound_line(make_transport, clock, paths):
    opener = FakeOpener(ok(b'{"n": 1}'))
    first = make_transport(opener).get(ARXIV, purpose="first")
    assert first.status == 200 and not first.from_cache
    second = make_transport(opener).get(ARXIV, purpose="second")          # another "process"
    assert second.from_cache and second.body == b'{"n": 1}' and second.status == 200
    assert len(opener.requests) == 1
    assert len(read_jsonl(paths.outbound_log)) == 1
    assert clock.slept == []                                              # a cached answer waits for nothing


def test_the_cache_expires_after_a_day_and_is_keyed_by_accept(make_transport, clock):
    opener = FakeOpener(ok())
    t = make_transport(opener)
    t.get(ARXIV)
    t.get(ARXIV, accept="application/atom+xml")
    assert len(opener.requests) == 2                                      # another Accept is another answer
    clock.now += 23 * 3600
    assert t.get(ARXIV).from_cache
    clock.now += 2 * 3600
    assert not t.get(ARXIV).from_cache and len(opener.requests) == 3
    assert not t.get(ARXIV, max_age=0).from_cache and len(opener.requests) == 4


def test_a_cached_body_round_trips_exactly(make_transport):
    text = "Naïve — résumé\r\nsecond line\nthird line\r".encode("utf-8")
    binary = bytes(range(256))
    t = make_transport(FakeOpener(ok(text), ok(binary)))
    t.get("https://example.org/text")
    t.get("https://example.org/binary")
    assert t.get("https://example.org/text").body == text
    assert t.get("https://example.org/binary").body == binary
    assert t.get("https://example.org/binary").from_cache


def test_errors_are_not_cached(make_transport):
    opener = FakeOpener((500, {}, b"oops"), ok())
    t = make_transport(opener)
    assert t.get("https://example.org/x").status == 500
    assert t.get("https://example.org/x").status == 200 and len(opener.requests) == 2


def test_one_outbound_line_per_real_request(make_transport, paths):
    opener = FakeOpener(ok(b"12345"))
    t = make_transport(opener)
    t.get(ARXIV, purpose="arxiv: record by ID")
    t.get(OA_SEARCH, purpose="openalex: title search")
    t.get(ARXIV)                                                          # cached: not a request
    lines = read_jsonl(paths.outbound_log)
    assert len(lines) == len(opener.requests) == t.requests == 2
    assert lines[0] == {"at": "2026-12-04T12:00:00+00:00", "host": "export.arxiv.org", "method": "GET",
                        "url": ARXIV, "purpose": "arxiv: record by ID", "status": 200, "bytes": 5,
                        "attempt": 1, "ms": lines[0]["ms"]}
    assert lines[1]["host"] == "api.openalex.org" and lines[1]["purpose"] == "openalex: title search"


# --------------------------------------------------------------------------- the OpenAlex budget


def test_openalex_budget_follows_the_headers_and_the_daily_count(make_transport, clock):
    headers = {"X-RateLimit-Remaining-USD": "0.05", "X-RateLimit-Cost-USD": "0.001", "X-RateLimit-Reset": "43200"}
    t = make_transport(FakeOpener(ok(**headers)), config=Config(openalex_daily_searches=80))
    assert t.budget_left(OPENALEX_HOST) == 80                             # nothing seen yet today
    assert t.budget_left("api.crossref.org") == UNLIMITED
    t.get(OA_SEARCH)
    assert t.budget_left(OPENALEX_HOST) == 45                             # (0.05 - 0.005 floor) / 0.001
    report = t.budget_report()
    assert report["search_units_used"] == 1.0 and report["remaining_usd"] == 0.05 and report["requests"] == 1


def test_openalex_daily_count_caps_searches_and_free_lookups_cost_nothing(make_transport, clock):
    search = ok(**{"X-RateLimit-Remaining-USD": "0.09", "X-RateLimit-Cost-USD": "0.001"})
    lookup = ok(**{"X-RateLimit-Remaining-USD": "0.09", "X-RateLimit-Cost-USD": "0"})
    t = make_transport(FakeOpener(search, search, lookup), config=Config(openalex_daily_searches=2))
    t.get(OA_SEARCH + "&a=1")
    assert t.budget_left(OPENALEX_HOST) == 1
    t.get(OA_SEARCH + "&a=2")
    assert t.budget_left(OPENALEX_HOST) == 0
    t.get("https://api.openalex.org/works/W1")
    assert t.budget_report()["search_units_used"] == 2.0
    clock.now += 24 * 3600                                                # the next UTC day starts clean
    assert t.budget_left(OPENALEX_HOST) == 2


def test_openalex_cost_is_estimated_when_the_header_is_missing(make_transport):
    t = make_transport(FakeOpener(ok()))
    t.get(OA_SEARCH)
    t.get("https://api.openalex.org/works?filter=doi:10.1/x")
    t.get("https://api.openalex.org/works/W1")
    assert t.budget_report()["search_units_used"] == pytest.approx(1.1)


def test_a_spent_openalex_budget_is_not_retried_and_rests_until_the_reset(make_transport, clock):
    spent = (429, {"X-RateLimit-Remaining-USD": "0", "X-RateLimit-Reset": "7200"}, b'{"error": "budget"}')
    opener = FakeOpener(spent)
    t = make_transport(opener)
    r = t.get(OA_SEARCH)
    assert r.status == 429 and len(opener.requests) == 1
    assert t.budget_left(OPENALEX_HOST) == 0
    left, reason = t.cooloff(OPENALEX_HOST)
    assert left == pytest.approx(7200.0) and reason == "budget spent"


# --------------------------------------------------------------------------- classify, replay, record


def test_classify():
    def r(status, ctype="application/json", body=b"{}", **kw):
        return HttpResponse(status=status, headers={"Content-Type": ctype}, body=body, **kw)
    assert classify(r(200))[0] == "ok"
    assert classify(r(404))[0] == "not_found"
    assert classify(r(429))[0] == "rate_limited"
    assert classify(r(400))[0] == "client_error"
    assert classify(r(500))[0] == "server_error"
    assert classify(r(403))[0] == "needs_auth_or_forbidden"
    assert classify(r(403, body=b'{"name": "ChallengeRequiredError", "url": "https://x/challenge?y"}'))[0] == "blocked"
    assert classify(r(200, "text/html; charset=utf-8", b"<html>Just a moment...</html>"))[0] == "blocked"
    assert classify(r(200, "text/html", b"<html>fine</html>"), accept="text/html")[0] == "ok"
    assert classify(r(200, redirects=[[302, "https://openreview.net/challenge?x=1"]]))[0] == "blocked"
    # A paper may be about CAPTCHAs: a marker inside a JSON answer is not a block page.
    assert classify(r(200, body=b'{"title": "Breaking CAPTCHA with deep learning"}'))[0] == "ok"
    assert classify(r(200, "application/atom+xml", b"<feed/>"), accept="application/atom+xml")[0] == "ok"
    assert classify(HttpResponse(error="network: TimeoutError: timed out"))[0] == "network_error"


def test_replay_serves_recorded_answers_and_raises_on_an_unknown_url(tmp_path):
    inner = ReplayTransport()
    inner.add("https://api.crossref.org/works/10.1%2Fx", body=b'{"message": {}}',
              headers={"Content-Type": "application/json", "Set-Cookie": "session=1"})
    recorder = RecordingTransport(inner, tmp_path / "fx")
    recorder.get("https://api.crossref.org/works/10.1%2Fx", purpose="crossref: work by DOI")
    assert len(recorder.saved) == 1 and "set-cookie" not in recorder.saved[0].read_text(encoding="utf-8").lower()

    replay = ReplayTransport(tmp_path / "fx")
    r = replay.get("https://api.crossref.org/works/10.1%2Fx")
    assert r.status == 200 and r.json() == {"message": {}} and not r.from_cache
    with pytest.raises(UnknownRequest):
        replay.get("https://api.crossref.org/works/10.1%2Fnever-recorded")
    assert [q["url"] for q in replay.requests] == ["https://api.crossref.org/works/10.1%2Fx",
                                                   "https://api.crossref.org/works/10.1%2Fnever-recorded"]
