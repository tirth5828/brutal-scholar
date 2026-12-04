"""Fakes shared by the source tests. Nothing here opens a socket to the outside."""
import email.message
import io
import os
import urllib.error
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
T0 = 1_796_385_600.0          # 2026-12-04 12:00:00 UTC


class FakeClock:
    """A clock that only moves when somebody sleeps."""

    def __init__(self, start: float = T0):
        self.now = start
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class _Answer:
    def __init__(self, url, status, headers, body):
        self.status, self._url, self._body = status, url, body
        self.headers = email.message.Message()
        for k, v in headers.items():
            self.headers[k] = v

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._body


class FakeOpener:
    """Stands in for urllib's opener. Answers in order (the last one repeats) and keeps every Request.

    An answer is (status, headers, body) or an exception to raise.
    """

    def __init__(self, *answers):
        self.answers = list(answers) or [(200, {"Content-Type": "application/json"}, b"{}")]
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        status, headers, body = answer
        if status >= 400:
            msg = email.message.Message()
            for k, v in headers.items():
                msg[k] = v
            raise urllib.error.HTTPError(request.full_url, status, "error", msg, io.BytesIO(body))
        return _Answer(request.full_url, status, headers, body)


class CountingTransport:
    """A transport that must not be used: it counts every call and answers "network down"."""

    def __init__(self, budget=None):
        self.calls: list[str] = []
        self.budget = budget

    def get(self, url, *, accept="application/json", purpose=""):
        from brutal_scholar.http import HttpResponse
        self.calls.append(url)
        return HttpResponse(url=url, accept=accept, error="network: counted")

    def budget_left(self, host):
        from brutal_scholar.http import UNLIMITED
        return UNLIMITED if self.budget is None else self.budget


class NothingThereTransport:
    """A counting transport whose sources answer, and have nothing: arXiv an empty feed, the others 404.

    `searches` are the calls that carried a title (OpenAlex `search=`, arXiv `search_query=`,
    Crossref `query.bibliographic=`); `lookups` are the calls that carried only an identifier.
    """

    EMPTY_FEED = b"<?xml version='1.0' encoding='UTF-8'?><feed xmlns=\"http://www.w3.org/2005/Atom\"></feed>"

    def __init__(self):
        self.calls: list[str] = []

    def get(self, url, *, accept="application/json", purpose=""):
        from brutal_scholar.http import HttpResponse
        self.calls.append(url)
        if "arxiv.org" in url:
            return HttpResponse(status=200, headers={"Content-Type": "application/atom+xml"}, body=self.EMPTY_FEED,
                                url=url, accept=accept)
        return HttpResponse(status=404, headers={"Content-Type": "application/json"}, body=b"{}", url=url,
                            accept=accept)

    @property
    def searches(self) -> list[str]:
        return [u for u in self.calls if "search=" in u or "search_query=" in u or "query." in u]

    @property
    def lookups(self) -> list[str]:
        return [u for u in self.calls if u not in self.searches]


class GuardedEnviron(dict):
    """os.environ, but it remembers every look at a watched name and every walk over all names."""

    WATCHED = {"OPENALEX_API_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
               "CROSSREF_MAILTO", "EMAIL", "S2_API_KEY"}

    def __init__(self, real):
        super().__init__(real)
        self.touched: list[str] = []

    def _note(self, key):
        if isinstance(key, str) and key.upper() in self.WATCHED:
            self.touched.append(key)

    def __getitem__(self, key):
        self._note(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._note(key)
        return super().get(key, default)

    def __contains__(self, key):
        self._note(key)
        return super().__contains__(key)

    def __iter__(self):
        self.touched.append("<walked every name>")
        return super().__iter__()

    def items(self):
        self.touched.append("<walked every name>")
        return super().items()

    def keys(self):
        self.touched.append("<walked every name>")
        return super().keys()

    def values(self):
        self.touched.append("<walked every name>")
        return super().values()

    def copy(self):
        self.touched.append("<walked every name>")
        return dict(super().items())


SECRET = "planted-secret-value-do-not-send"
PROXY = "http://127.0.0.1:9"       # the discard port: a request sent through it fails


@pytest.fixture
def planted_env(monkeypatch):
    """Plant a key and proxies in the environment and watch who looks at them."""
    for name in ("OPENALEX_API_KEY", "OPENAI_API_KEY", "S2_API_KEY", "CROSSREF_MAILTO"):
        monkeypatch.setenv(name, SECRET)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, PROXY)
    guard = GuardedEnviron(os.environ)
    monkeypatch.setattr(os, "environ", guard)
    return guard


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def paths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir).ensure()


@pytest.fixture
def make_transport(paths, clock):
    """make_transport(opener, config=None, **kw) -> an HttpTransport on the fake clock."""
    from brutal_scholar.http import HttpTransport

    def make(opener=None, config=None, **kw):
        return HttpTransport(paths, config=config, clock=clock, sleep=clock.sleep,
                             opener=opener or FakeOpener(), **kw)
    return make


@pytest.fixture
def replay():
    from brutal_scholar.http import ReplayTransport
    return ReplayTransport(FIXTURES)


@pytest.fixture
def sources(replay):
    from brutal_scholar.sources import Sources
    return Sources(replay)
