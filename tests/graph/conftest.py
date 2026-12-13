"""Fixtures for the citation neighbourhood tests (workstream K1)."""
import pytest


@pytest.fixture
def paths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir).ensure()


@pytest.fixture
def use(monkeypatch):
    """use(transport): every request of this test's commands goes through `transport`."""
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


@pytest.fixture
def offline(paths):
    from brutal_scholar.config import load_config, save_config
    cfg = load_config(paths)
    cfg.offline = True
    save_config(paths, cfg)
