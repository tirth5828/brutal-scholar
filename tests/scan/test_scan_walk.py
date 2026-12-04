"""iter_candidates and the rules: what is yielded, in what order, and that nothing is opened."""
import builtins
import os

import pytest

from brutal_scholar.errors import BSError
from brutal_scholar.fsutil import write_json_atomic
from brutal_scholar.scan import (SKIP_DIRS, Rules, acl_from_name, arxiv_from_name, empty_rules, in_latex_project,
                                 iter_candidates, load_rules, looks_personal_name)

GARBAGE = b"not a pdf; opening this file would be a bug"


def touch(path, content: bytes = GARBAGE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def names(cands):
    return [c.name for c in cands]


@pytest.fixture
def no_open(monkeypatch):
    """Any attempt to open a file, or to load pypdf, fails the test."""
    def refuse(*a, **k):
        raise AssertionError(f"a file was opened: {a[:1]}")
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(os, "open", refuse)
    monkeypatch.setitem(__import__("sys").modules, "pypdf", None)


def test_personal_name_is_marked_and_never_opened(tmp_path, no_open):
    touch(tmp_path / "resume_2024.pdf")
    touch(tmp_path / "Offer Letter - Acme.PDF")
    touch(tmp_path / "herds.pdf")
    by_name = {c.name: c for c in iter_candidates([tmp_path])}
    assert by_name["resume_2024.pdf"].name_verdict == "personal"
    assert by_name["Offer Letter - Acme.PDF"].name_verdict == "personal"
    assert by_name["herds.pdf"].name_verdict is None


def test_candidate_fields_come_from_name_and_stat(tmp_path, no_open):
    f = touch(tmp_path / "sub dir" / "2301.12345v2.pdf", b"x" * 321)
    touch(tmp_path / "2024.acl-long.12.pdf")
    touch(tmp_path / "arXiv-2209.00001.pdf")
    touch(tmp_path / "cv_2301.12345.pdf")           # personal word first: the ID is not at the start
    touch(tmp_path / "2301.12345_invoice.pdf")      # an ID at the start outranks a personal word
    by_name = {c.name: c for c in iter_candidates([tmp_path])}
    c = by_name["2301.12345v2.pdf"]
    assert (c.arxiv_from_name, c.arxiv_version_from_name, c.acl_from_name) == ("2301.12345", "v2", None)
    assert (c.size, c.mtime_ns) == (321, f.stat().st_mtime_ns)
    assert c.path == str(f).replace("\\", "/") and os.path.isabs(c.path) and "\\" not in c.path
    assert by_name["2024.acl-long.12.pdf"].acl_from_name == "2024.acl-long.12"
    assert by_name["arXiv-2209.00001.pdf"].arxiv_from_name == "2209.00001"
    assert by_name["cv_2301.12345.pdf"].name_verdict == "personal"
    assert by_name["2301.12345_invoice.pdf"].name_verdict is None


def test_only_pdfs_are_yielded(tmp_path, no_open):
    for n in ("a.pdf", "B.PDF", "c.pdf.txt", "d.bib", "e.tex", "pdf"):
        touch(tmp_path / n)
    (tmp_path / "folder.pdf").mkdir()
    assert names(iter_candidates([tmp_path])) == ["a.pdf", "B.PDF"]


def test_skip_dirs_and_dot_folders_are_not_walked(tmp_path, no_open):
    touch(tmp_path / "keep" / "a.pdf")
    for d in sorted(SKIP_DIRS) + ["Figures", "RESULTS", ".hidden", ".Trash-1000"]:
        touch(tmp_path / d / "inside.pdf")
        touch(tmp_path / "keep" / d / "deeper" / "inside.pdf")
    assert names(iter_candidates([tmp_path])) == ["a.pdf"]


def test_order_is_fixed(tmp_path, no_open):
    for rel in ("b/2.pdf", "b/1.pdf", "A/z.pdf", "a2/x.pdf", "Zeta.pdf", "alpha.pdf", "b/c/deep.pdf", "Beta.pdf"):
        touch(tmp_path / rel)
    first = [c.path for c in iter_candidates([tmp_path])]
    assert first == [c.path for c in iter_candidates([tmp_path])]
    rel = [p[len(str(tmp_path)) + 1:] for p in first]
    assert rel == ["alpha.pdf", "Beta.pdf", "Zeta.pdf", "A/z.pdf", "a2/x.pdf", "b/1.pdf", "b/2.pdf", "b/c/deep.pdf"]


def test_overlapping_roots_yield_each_file_once(tmp_path, no_open):
    touch(tmp_path / "top.pdf")
    touch(tmp_path / "sub" / "inner.pdf")
    touch(tmp_path / "sub" / "deeper" / "leaf.pdf")
    sub = tmp_path / "sub"
    for roots in ([tmp_path, sub], [sub, tmp_path], [tmp_path, tmp_path], [sub, sub / "deeper", tmp_path],
                  [tmp_path, str(sub) + os.sep, tmp_path / "sub" / ".." / "sub"]):
        got = [c.path for c in iter_candidates(roots)]
        assert len(got) == len(set(got)) == 3, roots
    assert names(iter_candidates([sub, tmp_path])) == ["inner.pdf", "leaf.pdf", "top.pdf"]


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="file names are case-sensitive here")
def test_roots_that_differ_only_in_case_are_one_root(tmp_path, no_open):
    touch(tmp_path / "Papers" / "a.pdf")
    got = list(iter_candidates([tmp_path / "Papers", tmp_path / "PAPERS", tmp_path / "papers"]))
    assert names(got) == ["a.pdf"]


def test_a_root_may_be_a_single_pdf_and_missing_roots_are_ignored(tmp_path, no_open):
    f = touch(tmp_path / "one.pdf")
    touch(tmp_path / "other.pdf")
    assert names(iter_candidates([f])) == ["one.pdf"]
    assert names(iter_candidates([tmp_path / "nowhere", f, tmp_path])) == ["one.pdf", "other.pdf"]
    assert list(iter_candidates([])) == []


def test_rules_skip_folders_by_name_and_by_path(tmp_path, no_open):
    for rel in ("keep/a.pdf", "slides/b.pdf", "keep/Slides/c.pdf", "old/scans/d.pdf", "other/scans/e.pdf",
                "old/scans/deep/f.pdf", "old/g.pdf"):
        touch(tmp_path / rel)
    rules = {"skip_folders": ["SLIDES", str(tmp_path / "old" / "scans")]}
    assert names(iter_candidates([tmp_path], rules)) == ["a.pdf", "g.pdf", "e.pdf"]
    # the same rules as objects, with forward slashes and another case
    rules = {"skip_folders": [{"name": "slides", "why": "teaching"},
                              {"path": str(tmp_path / "OLD" / "scans").replace("\\", "/") if os.path.normcase("A") != "A"
                               else str(tmp_path / "old" / "scans")}]}
    assert names(iter_candidates([tmp_path], rules)) == ["a.pdf", "g.pdf", "e.pdf"]
    # a root inside a skipped folder yields nothing
    assert list(iter_candidates([tmp_path / "old" / "scans" / "deep"], rules)) == []


def test_rules_skip_name_patterns(tmp_path, no_open):
    for rel in ("herds_poster.pdf", "Herds_POSTER.pdf2", "homework3.pdf", "paper.pdf", "teaching/notes.pdf",
                "research/notes.pdf"):
        touch(tmp_path / rel)
    rules = {"skip_name_patterns": ["*_poster.pdf", "HOMEWORK*", {"pattern": "*/teaching/*.pdf"}]}
    assert names(iter_candidates([tmp_path], rules)) == ["paper.pdf", "notes.pdf"]
    assert [c.path for c in iter_candidates([tmp_path], rules)][1].endswith("research/notes.pdf")


def test_treat_as_paper_by_path_marks_the_candidate(tmp_path, no_open):
    offer = touch(tmp_path / "offer_curves.pdf")
    touch(tmp_path / "offer_letter.pdf")
    poster = touch(tmp_path / "herds_poster.pdf")
    rules = {"treat_as_paper": [str(offer), {"path": str(poster).replace("\\", "/")}, "0123456789abcdef0123"],
             "skip_name_patterns": ["*_poster.pdf"]}
    by_name = {c.name: c.name_verdict for c in iter_candidates([tmp_path], rules)}
    assert by_name == {"offer_curves.pdf": "paper", "offer_letter.pdf": "personal", "herds_poster.pdf": "paper"}


def test_rules_may_be_passed_compiled_or_empty(tmp_path, no_open):
    touch(tmp_path / "slides" / "a.pdf")
    touch(tmp_path / "b.pdf")
    compiled = Rules.of({"skip_folders": ["slides"]})
    assert Rules.of(compiled) is compiled
    assert names(iter_candidates([tmp_path], compiled)) == ["b.pdf"]
    for nothing in (None, {}, empty_rules(), {"skip_folders": None, "unknown": 1}):
        assert names(iter_candidates([tmp_path], nothing)) == ["b.pdf", "a.pdf"]


def test_in_latex_project(tmp_path, no_open):
    touch(tmp_path / "proj" / "main.tex")
    touch(tmp_path / "proj" / "Refs.BIB")
    touch(tmp_path / "proj" / "main.pdf")
    touch(tmp_path / "proj" / "build" / "main.pdf")
    touch(tmp_path / "proj" / "build" / "deeper" / "main.pdf")
    touch(tmp_path / "notes" / "notes.tex")
    touch(tmp_path / "notes" / "notes.pdf")
    touch(tmp_path / "papers" / "a.pdf")
    assert in_latex_project(tmp_path / "proj" / "main.pdf") is True
    assert in_latex_project(str(tmp_path / "proj" / "build" / "main.pdf")) is True     # one folder up
    assert in_latex_project(tmp_path / "proj" / "build" / "deeper" / "main.pdf") is False
    assert in_latex_project(tmp_path / "notes" / "notes.pdf") is False                 # .tex but no .bib
    assert in_latex_project(tmp_path / "papers" / "a.pdf") is False
    assert in_latex_project(tmp_path / "nowhere" / "x.pdf") is False


def test_load_rules(tmp_path):
    assert load_rules(tmp_path / "missing.json") == empty_rules()
    write_json_atomic(tmp_path / "rules.json", {"skip_folders": ["slides"], "note": "kept"})
    rules = load_rules(tmp_path / "rules.json")
    assert rules["skip_folders"] == ["slides"] and rules["treat_as_paper"] == [] and rules["note"] == "kept"
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(BSError) as err:
        load_rules(tmp_path / "bad.json")
    assert err.value.code == "BAD_RULES"
    (tmp_path / "list.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(BSError):
        load_rules(tmp_path / "list.json")


@pytest.mark.parametrize("name,expected", [
    ("2301.12345.pdf", ("2301.12345", None)), ("2301.12345v12.pdf", ("2301.12345", "v12")),
    ("arxiv_2301.12345v2 (1).pdf", ("2301.12345", "v2")), ("1706.03762v7.PDF", ("1706.03762", "v7")),
    ("paper-2301.12345.pdf", (None, None)), ("2301.123456789.pdf", (None, None)), ("2024.acl-long.12.pdf", (None, None)),
])
def test_arxiv_from_name(name, expected):
    assert arxiv_from_name(name) == expected


@pytest.mark.parametrize("name,expected", [
    ("2024.acl-long.12.pdf", "2024.acl-long.12"), ("2023.EMNLP-Main.7.pdf", "2023.emnlp-main.7"),
    ("2024.acl-long.12 (1).pdf", None), ("2301.12345.pdf", None), ("acl-2024.pdf", None),
])
def test_acl_from_name(name, expected):
    assert acl_from_name(name) == expected


@pytest.mark.parametrize("name,expected", [
    ("resume_2024.pdf", True), ("Tirth-CV.pdf", True), ("offer letter.pdf", True), ("boarding-pass.pdf", True),
    ("covid.pdf", False), ("scanning-tunnelling.pdf", False), ("identity.pdf", False), ("attention.pdf", False),
])
def test_looks_personal_name(name, expected):
    assert looks_personal_name(name) is expected
