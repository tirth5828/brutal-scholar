"""Root test config. CONTRACT FILE: owned by the lead.

Every test runs with: no network, no real model, and an app home in a temp folder.
"""
import json
import socket

import pytest


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path, request):
    monkeypatch.setenv("BRUTAL_SCHOLAR_HOME", str(tmp_path / "app-home"))
    if "slow" not in request.keywords:
        monkeypatch.setenv("BRUTAL_SCHOLAR_EMBEDDER", "fake")
    if "live" not in request.keywords:
        real_connect = socket.socket.connect

        def _guarded(self, address, *a, **k):
            # Loopback stays open: asyncio's event loop on Windows needs a local socket pair.
            host = address[0] if isinstance(address, tuple) else ""
            if host in ("127.0.0.1", "::1", "localhost"):
                return real_connect(self, address, *a, **k)
            raise RuntimeError(f"network access is blocked in tests: {address!r}")
        monkeypatch.setattr(socket.socket, "connect", _guarded)


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def cli(capsys, data_dir):
    """Run the command in-process: cli("search", "query") -> (exit_code, payload)."""
    from brutal_scholar.cli import main

    def run(*argv, data=True):
        full = (["--data-dir", str(data_dir)] if data else []) + ["--json", *map(str, argv)]
        code = main(full)
        out = capsys.readouterr().out.strip().splitlines()
        return code, json.loads(out[-1])
    return run
