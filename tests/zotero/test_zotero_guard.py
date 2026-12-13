"""The one loopback allowance: Zotero's local API at exactly 127.0.0.1:23119 or localhost:23119.

Every other loopback or private host and port stays refused, by every transport, on the first
request and on a redirect. The allowance lives in http.py and only zotero.py uses it.
"""
import json
import re
import socket
import urllib.request
from pathlib import Path

import pytest
from zotkit import API, FakeZotero, ok

from brutal_scholar.http import (HttpTransport, UnsafeUrl, ZoteroLocalTransport, check_public_url,
                                 check_zotero_url, classify)
from brutal_scholar.paths import DataPaths

SRC = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "python" / "src" / "brutal_scholar"

ALLOWED = [f"{API}/items/top?limit=1", "http://localhost:23119/api/users/0/items", "http://127.0.0.1:23119/api/"]

REFUSED = [
    # this machine, on any other port or scheme
    "http://127.0.0.1:23120/api/users/0/items", "http://127.0.0.1/api/users/0/items",
    "http://127.0.0.1:80/api/", "http://localhost:8080/api/", "http://localhost/api/",
    "https://127.0.0.1:23119/api/users/0/items", "http://127.0.0.2:23119/api/", "http://[::1]:23119/api/",
    "http://[::ffff:127.0.0.1]:23119/api/", "http://0.0.0.0:23119/api/", "http://localhost.:23119/api/",
    "http://printer.localhost:23119/api/", "http://2130706433:23119/api/",
    # the local network and the cloud metadata address, on Zotero's port too
    "http://10.0.0.5:23119/api/", "http://192.168.1.1:23119/api/", "http://172.16.0.1:23119/api/",
    "http://169.254.169.254:23119/api/", "http://169.254.169.254/latest/meta-data/",
    # Zotero's port, but outside its read API or with a login smuggled in
    "http://127.0.0.1:23119/connector/ping", "http://127.0.0.1:23119/", "http://127.0.0.1:23119",
    "http://127.0.0.1:23119/api/../connector/ping", "http://127.0.0.1:23119/api/%2e%2e/connector/ping",
    "http://127.0.0.1:23119/api/users/0/items/./x", "http://127.0.0.1:23119/api\\..\\connector",
    "http://user@127.0.0.1:23119/api/", "http://evil.example@127.0.0.1:23119/api/",
    "http://127.0.0.1:23119@evil.example/api/",
    # the public web: the Zotero transport talks to Zotero only
    "https://api.openalex.org/works?search=x", "https://example.org/api/x",
    "file:///C:/Users/x/Zotero/storage/ABCD1234/a.pdf", "ftp://127.0.0.1:23119/api/",
]


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir)


@pytest.fixture(autouse=True)
def _no_lookups(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("the Zotero guard looked a name up"))


@pytest.mark.parametrize("url", ALLOWED)
def test_the_allowance_is_exactly_zoteros_local_api(url):
    check_zotero_url(url)


@pytest.mark.parametrize("url", REFUSED)
def test_every_other_address_is_refused_by_the_zotero_guard(url):
    with pytest.raises(UnsafeUrl) as err:
        check_zotero_url(url)
    assert err.value.code == "UNSAFE_URL" and err.value.fix


@pytest.mark.parametrize("url", ALLOWED)
def test_the_public_guard_still_refuses_zoteros_port(url):
    with pytest.raises(UnsafeUrl):
        check_public_url(url, resolve=False)


def test_the_ordinary_transport_never_reaches_zotero(paths):
    opener = FakeZotero({ALLOWED[0]: ok([])})
    t = HttpTransport(paths, opener=opener, max_attempts=1)
    for url in ALLOWED:
        r = t.get(url)
        assert r.status == 0 and classify(r)[0] == "refused"
    assert opener.requests == [] and t.requests == 0


def test_the_zotero_transport_sends_only_to_zotero(paths):
    opener = FakeZotero({f"{API}/items/top?limit=1": ok([])})
    t = ZoteroLocalTransport(paths, opener=opener)
    assert t.get(f"{API}/items/top?limit=1").status == 200
    for url in REFUSED:
        r = t.get(url)
        assert r.status == 0 and r.error.startswith("refused:"), url
    assert opener.urls == [f"{API}/items/top?limit=1"]
    refusals = [json.loads(x) for x in paths.outbound_log.read_text(encoding="utf-8").splitlines()]
    assert sum(1 for r in refusals if r.get("refused")) == len(REFUSED)


def test_the_zotero_transport_sends_two_headers_keeps_no_cache_and_no_pace(paths):
    opener = FakeZotero({f"{API}/items?limit=1": ok([])})
    t = ZoteroLocalTransport(paths, opener=opener)
    for _ in range(3):
        assert t.get(f"{API}/items?limit=1").status == 200 and not t.cache_hits
    assert len(opener.requests) == 3
    assert {k.lower() for k, _ in opener.requests[0].header_items()} == {"user-agent", "accept"}
    assert not paths.http_cache.exists() and not paths.http_state.exists()


def test_zotero_not_running_is_one_quick_answer_and_no_cooling_off(paths):
    from zotkit import refused
    opener = FakeZotero(down=refused())
    t = ZoteroLocalTransport(paths, opener=opener, sleep=lambda s: pytest.fail("the transport waited"))
    first = t.get(f"{API}/items?limit=1")
    second = t.get(f"{API}/items?limit=1")
    assert first.status == 0 and first.error.startswith("network:") and second.error.startswith("network:")
    assert len(opener.requests) == 2                 # no retry, and the second call was not held back


@pytest.mark.parametrize("target", [u for u in REFUSED if u.startswith(("http://", "https://"))])
def test_a_redirect_from_zotero_to_anywhere_else_is_not_followed(paths, target):
    t = ZoteroLocalTransport(paths, opener=None)
    handler = t._redirects                           # the very handler this transport's real opener uses
    req = urllib.request.Request(f"{API}/items/top")
    assert handler.redirect_request(req, None, 302, "Found", {}, target) is None, target
    assert handler.refused or "@" in target          # a URL with a login is dropped by `refusal` before the guard


def test_a_redirect_within_zoteros_api_is_followed(paths):
    t = ZoteroLocalTransport(paths, opener=None)
    req = urllib.request.Request(f"{API}/items/top")
    assert t._redirects.redirect_request(req, None, 302, "Found", {}, "http://localhost:23119/api/users/0/items")


def test_a_redirect_to_zoteros_port_is_refused_for_every_other_transport(paths):
    t = HttpTransport(paths, opener=None)
    req = urllib.request.Request("https://api.openalex.org/works/W1")
    for target in ALLOWED:
        assert t._redirects.redirect_request(req, None, 302, "Found", {}, target) is None
        assert "not a public address" in t._redirects.refused or "port" in t._redirects.refused


def test_only_the_zotero_module_uses_the_allowance():
    users = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")
                   if re.search(r"ZoteroLocalTransport|check_zotero_url|ZOTERO_LOCAL|23119", p.read_text("utf-8")))
    assert users == ["http.py", "zotero.py"]


def test_the_default_guard_of_every_transport_is_still_the_public_one(paths):
    assert HttpTransport(paths)._guard is check_public_url
    assert ZoteroLocalTransport(paths)._guard is check_zotero_url
