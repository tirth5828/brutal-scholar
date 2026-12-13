"""A link from a source's record can never make this machine ask a private address (server-side request forgery).

`socket.getaddrinfo` is replaced in every test here: the network is blocked, and the answers
a hostile name server might give are what is being tested.
"""
import http.server
import json
import socket
import socketserver
import threading

import pytest
from disckit import replay
from disckit import paths, use  # noqa: F401  (fixtures)

from brutal_scholar import discover
from brutal_scholar.http import (FIXED_HOSTS, HttpResponse, HttpTransport, UnsafeUrl, _Redirects, check_public_url,
                                 classify, host_of, prefer_https)

PUBLIC = "93.184.216.34"


def _answers(*addresses):
    """A stand-in for socket.getaddrinfo that answers these addresses for any name."""
    def fake(host, port, *args, **kwargs):
        out = []
        for a in addresses:
            family = socket.AF_INET6 if ":" in a else socket.AF_INET
            out.append((family, socket.SOCK_STREAM, 6, "", (a, port, 0, 0) if family == socket.AF_INET6 else (a, port)))
        return out
    return fake


@pytest.fixture
def dns(monkeypatch):
    """dns(*addresses): every name resolves to these addresses. Records the names asked."""
    asked = []

    def set_answers(*addresses):
        inner = _answers(*addresses)

        def fake(host, port, *args, **kwargs):
            asked.append(host)
            return inner(host, port)
        monkeypatch.setattr(socket, "getaddrinfo", fake)
        return asked
    set_answers(PUBLIC)
    return set_answers


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin", "http://10.0.0.5/x", "http://192.168.1.1/", "http://172.16.0.1/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/x", "http://[::ffff:127.0.0.1]/x",
    "http://[::ffff:169.254.169.254]/x", "http://[fe80::1]/x", "http://0.0.0.0/", "http://224.0.0.1/",
    "http://localhost/x", "http://printer.localhost/x",
    "file:///etc/passwd", "ftp://example.org/paper.pdf", "gopher://example.org/",
    "https://user@example.org/paper.pdf", "https://user:pw@example.org/paper.pdf",
    "http://example.org:8080/paper.pdf", "https://example.org:22/x", "http://example.org:99999/x", "http://",
])
def test_a_non_public_or_odd_url_is_refused(dns, url):
    with pytest.raises(UnsafeUrl) as err:
        check_public_url(url)
    assert err.value.code == "UNSAFE_URL" and err.value.fix


@pytest.mark.parametrize("answers", [("127.0.0.1",), ("10.1.2.3",), ("169.254.169.254",), ("::1",),
                                     ("::ffff:192.168.0.1",), (PUBLIC, "192.168.0.7")])
def test_a_name_that_resolves_to_any_private_address_is_refused(dns, answers):
    dns(*answers)
    with pytest.raises(UnsafeUrl):
        check_public_url("https://repository.example.org/paper.pdf")


@pytest.mark.parametrize("url", ["https://example.org/paper.pdf", "http://example.org/paper.pdf",
                                 "https://example.org:443/x", f"http://{PUBLIC}/x", "https://[2606:4700::6810:84e5]/x"])
def test_a_public_address_passes(dns, url):
    dns(PUBLIC, "2606:4700::6810:84e5")
    check_public_url(url)


def test_a_name_that_does_not_resolve_is_a_network_problem_not_a_refusal(monkeypatch):
    def fail(*a, **k):
        raise socket.gaierror(11001, "getaddrinfo failed")
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(OSError):
        check_public_url("https://nowhere.example.org/x")


# --------------------------------------------------------------------------- in the transport


class _Opener:
    """Answers 200 with a PDF to anything, and remembers what it was asked."""

    def __init__(self):
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request.full_url)
        raise AssertionError("the guard should have stopped this request")


def test_the_transport_refuses_before_sending_and_logs_the_refusal(paths, dns):
    dns("169.254.169.254")
    t = HttpTransport(paths, max_attempts=1)                       # the real path: names are resolved
    r = t.get("https://metadata.example.org/latest", purpose="fetch: open-access PDF")
    assert r.status == 0 and r.error.startswith("refused:") and classify(r)[0] == "refused"
    assert t.requests == 0
    line = json.loads(paths.outbound_log.read_text(encoding="utf-8").splitlines()[-1])
    assert line["attempt"] == 0 and line["status"] == 0 and "not a public address" in line["refused"]
    assert line["purpose"] == "fetch: open-access PDF"


def test_a_literal_private_address_is_refused_even_with_a_fake_opener(paths, monkeypatch):
    opener = _Opener()
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("no lookup with a fake opener"))
    t = HttpTransport(paths, opener=opener, max_attempts=1)
    for url in ("http://127.0.0.1/x", "http://[::ffff:10.0.0.1]/x", "http://example.org:8080/x"):
        assert t.get(url).error.startswith("refused:")
    assert opener.requests == []


def test_the_fixed_api_hosts_are_not_looked_up(paths, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("a fixed API host was looked up"))

    class Ok(_Opener):
        def open(self, request, timeout=None):
            self.requests.append(request.full_url)
            raise OSError("not really sent")
    for host in sorted(FIXED_HOSTS):              # a transport each: arXiv's two hosts share one pace
        t = HttpTransport(paths, opener=Ok(), max_attempts=1, url_guard=lambda url, resolve=True: pytest.fail(url))
        assert not t.get(f"https://{host}/x").error.startswith("refused")
        paths.http_state.unlink(missing_ok=True)


def test_offline_means_no_lookup_either(paths, monkeypatch):
    from brutal_scholar.config import Config
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("looked up while offline"))
    r = HttpTransport(paths, config=Config(offline=True)).get("https://example.org/x")
    assert classify(r)[0] == "offline"


def test_a_redirect_to_a_private_address_is_not_followed(dns):
    dns(PUBLIC)
    import urllib.request
    handler = _Redirects(check_public_url, resolve=True)
    req = urllib.request.Request("https://api.openalex.org/works/W1")
    assert handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1/admin") is None
    assert "not a public address" in handler.refused
    handler.refused = ""
    assert handler.redirect_request(req, None, 302, "Found", {}, "http://example.org:8080/x") is None
    assert "port 8080" in handler.refused
    assert handler.redirect_request(req, None, 302, "Found", {}, "https://example.org/paper.pdf") is not None


class _Redirect(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        type(self).seen.append(self.path)
        self.send_response(302)
        self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/admin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_a_real_redirect_to_this_machine_is_refused_and_reported(paths):
    _Redirect.seen = []
    server = socketserver.TCPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    start = f"http://127.0.0.1:{server.server_address[1]}/start"

    def guard(url, *, resolve=True):              # let the test's own first request through, nothing else
        if url != start:
            check_public_url(url, resolve=resolve)
    try:
        r = HttpTransport(paths, timeout=10, max_attempts=1, url_guard=guard).get(start)
    finally:
        server.shutdown()
        server.server_close()
    assert _Redirect.seen == ["/start"]                           # /admin was never asked for
    assert r.status == 0 and r.body == b"" and r.error.startswith("refused: redirect not followed")
    assert classify(r)[0] == "refused"


# --------------------------------------------------------------------------- https, and fetch end to end


@pytest.mark.parametrize("given, wanted", [
    ("http://arxiv.org/pdf/1706.03762v7", "https://arxiv.org/pdf/1706.03762v7"),
    ("http://export.arxiv.org/abs/1706.03762", "https://export.arxiv.org/abs/1706.03762"),
    ("http://ARXIV.org:80/pdf/1", "https://arxiv.org/pdf/1"),
    ("http://example.org/x.pdf", "http://example.org/x.pdf"),
    ("http://arxiv.org:8080/pdf/1", "http://arxiv.org:8080/pdf/1"),
    ("https://arxiv.org/pdf/1", "https://arxiv.org/pdf/1"),
])
def test_arxiv_links_are_upgraded_to_https(given, wanted):
    assert prefer_https(given) == wanted


def test_a_poisoned_pdf_link_in_a_record_never_reaches_the_metadata_address(cli, use, paths, dns):
    """A source's record says the open-access PDF is at the cloud metadata address."""
    dns("169.254.169.254")
    doi = "10.1234/poisoned"
    metadata = replay()
    import urllib.parse
    from brutal_scholar.sources.openalex import BASE, SELECT
    record = {"id": "https://openalex.org/W9", "doi": f"https://doi.org/{doi}", "title": "Poisoned", "publication_year": 2020,
              "open_access": {"is_oa": True}, "primary_location": {}, "locations": [],
              "best_oa_location": {"is_oa": True, "pdf_url": "http://repo.example.org/paper.pdf", "license": "cc-by"}}
    metadata.add(f"{BASE}/works/doi:{urllib.parse.quote(doi, safe='/')}?select={SELECT}", body=json.dumps(record),
                 headers={"Content-Type": "application/json"})
    real = HttpTransport(paths, max_attempts=1)

    class Split:
        """The API hosts from the recording; any other host through the real transport and its guard."""
        def get(self, url, *, accept="application/json", purpose=""):
            if host_of(url) in FIXED_HOSTS:
                return metadata.get(url, accept=accept, purpose=purpose)
            return real.get(url, accept=accept, purpose=purpose)

        def budget_left(self, host):
            return 100

    use(Split())
    code, out = cli("sources", "fetch", doi)
    assert code == 0 and out["data"]["fetched"] is False
    assert "not a public address" in out["data"]["reason"] and real.requests == 0
    assert not paths.papers.exists() or not any(paths.papers.iterdir())
    refused = [json.loads(x) for x in paths.outbound_log.read_text(encoding="utf-8").splitlines()]
    assert refused[-1]["url"] == "http://repo.example.org/paper.pdf" and refused[-1]["attempt"] == 0
