"""Fixtures for the summary card tests (workstream K1)."""
import pytest


@pytest.fixture
def paths(data_dir):
    from brutal_scholar.paths import DataPaths
    return DataPaths(data_dir).ensure()


@pytest.fixture
def budget(paths):
    """budget(n): set the daily card budget in the data folder's config."""
    def _set(n: int):
        from brutal_scholar.config import load_config, save_config
        cfg = load_config(paths)
        cfg.card_daily_budget = n
        save_config(paths, cfg)
    return _set
