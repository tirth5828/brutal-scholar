"""Fixtures for the ingest tests (workstream G).

The scanner and the resolver are being rebuilt by other workstreams, so these tests pin what
they must not depend on: `probes` wraps the real `scan.probe_pdf` (real bytes, real hashes),
counts every open, and fixes the verdict of the two files whose verdict is a judgement call.
"""
import os
import shutil

import pytest

from brutal_scholar import scan
from brutal_scholar.paths import DataPaths
from brutal_scholar.store import Store
from helpers.pdfgen import FILLER, PAPERS, make_paper, make_plain

SECRET = "PRIVATE-MARKER-7731"
PERSONAL_TEXT = f"Dear hiring committee, {SECRET}. I am writing to apply for the position. " + FILLER * 3


class Killed(BaseException):
    """Stands in for a hard kill: nothing in ingest catches it, so no journal line follows the start line."""


class Probes:
    """The real probe, counted. Names starting with `unsure-` or `private-` get a pinned verdict."""

    def __init__(self, real):
        self.real = real
        self.calls: list[str] = []
        self.candidates: list = []                        # the candidate handed over with each call
        self.raise_at: dict[int, BaseException] = {}      # 1-based call number -> what to raise instead
        self.raise_for: dict[str, BaseException] = {}     # file name -> what to raise instead
        self.pins = {"unsure-": ("unsure", ["no references section found"]),
                     "private-": ("personal", [f"page 1 reads like a personal document: {SECRET}"])}
        self.override = {}                                # file name -> function(probe) -> probe

    def __call__(self, path, candidate=None):
        path = str(path).replace("\\", "/")
        name = os.path.basename(path)
        self.calls.append(path)
        self.candidates.append(candidate)
        exc = self.raise_at.pop(len(self.calls), None) or self.raise_for.get(name)
        if exc is not None:
            raise exc
        probe = self.real(path, candidate)
        for prefix, (verdict, reasons) in self.pins.items():
            if name.startswith(prefix):
                probe.verdict, probe.reasons = verdict, list(reasons)
                if verdict == "personal":
                    # Whatever a scanner may hand back for a personal file, ingest must write none of it.
                    probe.pages = [PERSONAL_TEXT] * 4
                    probe.title = probe.meta_title = f"Letter {SECRET}"
                    probe.author_lines, probe.flags = [f"Sender {SECRET}"], [SECRET]
        if name in self.override:
            probe = self.override[name](probe)
        return probe

    def names(self) -> list[str]:
        return [os.path.basename(p) for p in self.calls]


@pytest.fixture
def secret():
    return SECRET


@pytest.fixture
def killed():
    return Killed


@pytest.fixture
def probes(monkeypatch):
    p = Probes(scan.probe_pdf)
    monkeypatch.setattr(scan, "probe_pdf", p)
    return p


@pytest.fixture
def paths(data_dir):
    return DataPaths(data_dir)


@pytest.fixture
def root(tmp_path):
    return tmp_path / "pdfs"


@pytest.fixture
def tree(root):
    """Three papers, a personal file by name, one by text, slides, and an unsure file in a subfolder."""
    for name, spec in PAPERS.items():
        make_paper(root / f"{name}.pdf", **spec)
    make_plain(root / "resume_final.pdf", "Curriculum vitae. Work experience: ten years.", pages=2)
    make_plain(root / "private-memo.pdf", PERSONAL_TEXT, pages=4)
    make_plain(root / "slides.pdf", "Quarterly update. Agenda. Next steps.", pages=1)
    make_paper(root / "sub" / "unsure-report.pdf", title="A Report Without A Reference List",
               abstract="This report describes a pilot study of river otters. " * 5,
               intro="Otters were observed along two rivers for one season. " * 8, references=False)
    return root


def _stat(root):
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def untouched(root):
    """snapshot = untouched() after the tree is built; snapshot() at the end asserts no source file changed."""
    def snapshot():
        before = _stat(root)

        def check():
            assert _stat(root) == before
        return check
    return snapshot


@pytest.fixture
def library(paths):
    """library() -> the entries now on disk (a fresh read each time)."""
    def read():
        return [e for e in Store(paths).iter_entries() if not e.merged_into]
    return read


@pytest.fixture
def grep_data(data_dir):
    """grep_data(text) -> files under the data folder whose bytes contain the text."""
    def find(text: str):
        needle = text.encode("utf-8")
        return [str(p) for p in data_dir.rglob("*") if p.is_file() and needle in p.read_bytes()]
    return find


@pytest.fixture
def fwd():
    return lambda path: str(path).replace("\\", "/")


@pytest.fixture
def copy_file():
    def copy(src, dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return dst
    return copy
