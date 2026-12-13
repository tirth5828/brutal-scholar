"""Fixtures for the venue tests: ccfddl replayed from fixtures/, a fixed today, and a dblp stand-in."""
import pytest

from venuekit import FIXTURES, TODAY, DownTransport, FakeDblp, ccfddl_acc, ccfddl_conf


@pytest.fixture
def replay():
    from brutal_scholar.http import ReplayTransport
    return ReplayTransport(FIXTURES)


@pytest.fixture
def venue_env(monkeypatch, replay):
    """The command sees the replayed ccfddl files and a fixed today."""
    from brutal_scholar import venues
    monkeypatch.setattr(venues, "make_transport", lambda paths, config: replay)
    monkeypatch.setattr(venues, "now_date", lambda: TODAY)
    return replay


@pytest.fixture
def down(monkeypatch):
    from brutal_scholar import venues
    t = DownTransport()
    monkeypatch.setattr(venues, "make_transport", lambda paths, config: t)
    monkeypatch.setattr(venues, "now_date", lambda: TODAY)
    return t


@pytest.fixture
def dblp(monkeypatch):
    from brutal_scholar import venues
    fake = FakeDblp()
    monkeypatch.setattr(venues, "dblp_client", lambda transport: fake)
    return fake


@pytest.fixture
def vpaths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir).ensure()


@pytest.fixture
def vdata():
    """ccfddl's data as the module holds it, built straight from the fixtures."""
    from brutal_scholar.venues import VenueData

    def make(conf=None, acc=None):
        return VenueData(conf if conf is not None else ccfddl_conf(), acc if acc is not None else ccfddl_acc(),
                         fetched_at="2026-12-13T00:00:00+00:00", origin="cache")
    return make
