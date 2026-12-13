"""Fakes shared by the source tests. Nothing here opens a socket to the outside."""
import pytest

from srckit import *  # noqa: F401,F403  (helpers and constants the fixtures below use)
from srckit import FIXTURES, FakeClock, GuardedEnviron, SECRET, PROXY  # noqa: F401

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
