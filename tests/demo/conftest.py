"""Fixtures for the demo tests (workstream G). Nothing here touches the network.

The demo's PDFs are never downloaded in tests: each manifest URL is answered by a
small generated PDF carrying that paper's title and arXiv stamp, through a
ReplayTransport.
"""
import unicodedata
from pathlib import Path

import pytest

from demokit import SOURCE, load_manifest, replay_for
from helpers.pdfgen import FILLER, make_paper


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


@pytest.fixture(scope="session")
def manifest():
    return load_manifest()


@pytest.fixture(scope="session")
def tiny_pdfs(tmp_path_factory):
    """PDF URL -> the bytes of a small generated paper for it (made once per session)."""
    folder = tmp_path_factory.mktemp("demo-pdfs")
    out = {}
    for p in load_manifest()["papers"]:
        title = _ascii(p["title"])
        path = make_paper(folder / f"{p['arxiv']}.pdf", title=title,
                          abstract=f"We study {title.lower()}. " * 3 + FILLER,
                          intro=f"This work is about {title.lower()}. " * 4 + FILLER * 2,
                          authors=_ascii(", ".join(p["authors"][:4])), body_pages=1,
                          arxiv_stamp=f"{p['arxiv']}{p['version']}")
        out[p["pdf"]] = path.read_bytes()
    return out


@pytest.fixture
def replay(tiny_pdfs, monkeypatch):
    """The demo's transport, replaced by a replay of the tiny PDFs. `replay.requests` lists every get()."""
    from brutal_scholar import demo
    rt = replay_for(tiny_pdfs)
    monkeypatch.setattr(demo, "make_transport", lambda paths, config: rt)
    return rt


@pytest.fixture
def no_network(monkeypatch):
    """The demo must not build a transport at all."""
    from brutal_scholar import demo

    def refuse(paths, config):
        raise AssertionError("the demo asked for a transport")
    monkeypatch.setattr(demo, "make_transport", refuse)


@pytest.fixture
def install(cli, tmp_path):
    """install(*flags, folder=None) -> (exit code, payload, folder). Runs `demo install` in-process."""
    def run(*flags, folder=None):
        folder = Path(folder or tmp_path / "demo")
        code, payload = cli("demo", "install", str(folder), "--source", str(SOURCE), *flags, data=False)
        return code, payload, folder
    return run

