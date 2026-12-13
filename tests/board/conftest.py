"""Fixtures for projects, experiments and the board (workstream F).

"Today" is pinned to 2026-12-13 through the clock in `projects.today`, never the real date.
"""
import json
from datetime import date

import pytest

from brutal_scholar import projects
from brutal_scholar.paths import DataPaths

TODAY = date(2026, 12, 13)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(projects, "today", lambda: TODAY)
    return TODAY


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir)


class Runner:
    def __init__(self, cli):
        self.cli = cli

    def __call__(self, *argv):
        """The command's data; the command must succeed."""
        code, out = self.cli(*argv)
        assert code == 0, out
        self.warnings = out["warnings"]
        return out["data"]

    def fail(self, *argv):
        """(exit code, error) of a command that must fail."""
        code, out = self.cli(*argv)
        assert code != 0, out
        assert out["ok"] is False
        return code, out["error"]


@pytest.fixture
def bs(cli):
    return Runner(cli)


@pytest.fixture
def write_watch(paths):
    def _write(*venues):
        paths.venues.mkdir(parents=True, exist_ok=True)
        paths.watch_list.write_text(json.dumps({"schema": 1, "venues": list(venues)}), encoding="utf-8")
    return _write
