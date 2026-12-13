"""Fixtures for the discovery tests. Nothing here opens a socket (the root conftest blocks it)."""
import pytest


@pytest.fixture
def paths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir).ensure()


@pytest.fixture
def use(monkeypatch):
    """use(transport): every `brutal-scholar sources ...` run in this test goes through `transport`."""
    def _use(transport):
        from brutal_scholar import discover
        monkeypatch.setattr(discover, "transport_for", lambda paths, config: transport)
        return transport
    return _use


@pytest.fixture
def no_transport(monkeypatch):
    """Fails the test if the command so much as builds a transport."""
    from brutal_scholar import discover

    def refuse(paths, config):
        raise AssertionError("a transport was built")
    monkeypatch.setattr(discover, "transport_for", refuse)
