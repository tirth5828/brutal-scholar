"""census and `brutal-scholar scan --census`: names, counts and paths; nothing is opened."""
import builtins
import os
import sys

import pytest

from brutal_scholar.fsutil import write_json_atomic
from brutal_scholar.scan import census

GARBAGE = b"not a pdf; opening this file would be a bug"


def touch(path, size: int = 10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(GARBAGE[:1] * size)
    return path


def fwd(path) -> str:
    return str(path).replace("\\", "/")


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "My Papers"
    touch(root / "2301.12345v2.pdf", 100)
    touch(root / "arxiv_2209.00001.pdf", 100)
    touch(root / "2024.acl-long.12.pdf", 50)
    touch(root / "resume_2024.pdf", 7)
    touch(root / "herds.pdf", 3)
    touch(root / "refs.bib")
    for i in range(4):
        touch(root / "nlp" / f"paper{i}.pdf", 10)
    touch(root / "nlp" / "anthology.bib.gz")
    touch(root / "drafts" / "herd-paper" / "main.tex")
    touch(root / "drafts" / "herd-paper" / "refs.bib")
    touch(root / "drafts" / "herd-paper" / "main.pdf", 20)
    touch(root / "drafts" / "notes-only" / "notes.tex")
    touch(root / "figures" / "plot.pdf", 999)
    touch(root / ".cache" / "x.pdf", 999)
    return root


def test_census_counts(tree):
    report = census([tree])
    assert report["capped"] is False and report["note"] == ""
    (rec,) = report["roots"]
    assert rec["root"] == fwd(tree) and rec["exists"] and rec["walked"] and rec["complete"]
    assert rec["pdfs"] == 10
    assert rec["arxiv_named"] == 2 and rec["acl_named"] == 1 and rec["personal_named"] == 1
    assert rec["total_bytes"] == 100 + 100 + 50 + 7 + 3 + 40 + 20
    assert rec["folders_skipped"] == 2                         # figures and .cache
    assert rec["top_folders"] == [{"path": fwd(tree), "pdfs": 5}, {"path": fwd(tree / "nlp"), "pdfs": 4},
                                  {"path": fwd(tree / "drafts" / "herd-paper"), "pdfs": 1}]
    assert rec["bib_file_count"] == 3
    assert sorted(rec["bib_files"]) == sorted(fwd(p) for p in (tree / "refs.bib", tree / "nlp" / "anthology.bib.gz",
                                                              tree / "drafts" / "herd-paper" / "refs.bib"))
    assert rec["latex_projects"] == [fwd(tree / "drafts" / "herd-paper")] and rec["latex_project_count"] == 1
    assert report["totals"]["pdfs"] == 10 and report["totals"]["total_bytes"] == rec["total_bytes"]


def test_census_opens_nothing(tree, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError(f"a file was opened: {a[:1]}")
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(os, "open", refuse)
    monkeypatch.setitem(sys.modules, "pypdf", None)
    report = census([tree], {"skip_folders": ["nlp"]})
    monkeypatch.undo()
    assert report["roots"][0]["pdfs"] == 6


def test_census_lists_at_most_ten_folders(tmp_path):
    for i in range(14):
        for j in range(i + 1):
            touch(tmp_path / f"folder{i:02d}" / f"p{j}.pdf")
    top = census([tmp_path])["roots"][0]["top_folders"]
    assert len(top) == 10
    assert [t["pdfs"] for t in top] == list(range(14, 4, -1))
    assert top[0]["path"].endswith("folder13")


def test_census_honours_rules(tree):
    rules = {"skip_folders": ["nlp"], "skip_name_patterns": ["herds*"],
             "treat_as_paper": [str(tree / "resume_2024.pdf")]}
    rec = census([tree], rules)["roots"][0]
    assert rec["pdfs"] == 5 and rec["skipped_by_rules"] == 1
    assert rec["personal_named"] == 0 and rec["folders_skipped"] == 3
    assert rec["bib_file_count"] == 2


def test_census_roots_missing_nested_and_repeated(tree, tmp_path):
    report = census([tree, tree / "nlp", tmp_path / "nowhere", tree])
    a, b, c, d = report["roots"]
    assert (a["pdfs"], b["pdfs"], d["pdfs"]) == (10, 4, 10)
    assert c["exists"] is False and c["walked"] is False and c["pdfs"] == 0
    assert report["totals"]["pdfs"] == 10                      # every file once
    assert report["totals"]["arxiv_named"] == 2


def test_census_stops_at_the_entry_cap_and_says_so(tmp_path):
    for i in range(6):
        for j in range(5):
            touch(tmp_path / f"d{i}" / f"p{j}.pdf")
    full = census([tmp_path])
    capped = census([tmp_path, tmp_path / "d0"], max_entries=12)
    assert full["totals"]["pdfs"] == 30 and not full["capped"]
    assert capped["capped"] is True and "lower bound" in capped["note"] and "12" in capped["note"]
    assert 0 < capped["totals"]["pdfs"] < 30
    assert capped["roots"][0]["complete"] is False
    assert capped["roots"][1]["walked"] is False               # the budget is shared by all roots
    assert capped["entries_seen"] >= 12


def test_census_stops_at_the_time_cap_and_says_so(tmp_path):
    for i in range(5):
        touch(tmp_path / f"d{i}" / "p.pdf")
    ticks = iter(range(0, 1000, 5))
    report = census([tmp_path], max_seconds=12, clock=lambda: float(next(ticks)))
    assert report["capped"] is True and "12 seconds" in report["note"]
    assert report["totals"]["pdfs"] < 5


def test_default_caps():
    from brutal_scholar.scan import CENSUS_MAX_ENTRIES, CENSUS_MAX_SECONDS
    assert (CENSUS_MAX_ENTRIES, CENSUS_MAX_SECONDS) == (60_000, 12.0)


# -- the command ------------------------------------------------------------------------------------------
def test_cli_census(cli, tree, data_dir):
    code, out = cli("scan", "--census", tree)
    assert code == 0, out
    assert out["command"] == "scan" and "content_notice" in out
    assert out["data"]["roots"][0]["pdfs"] == 10
    assert out["data"]["roots"][0]["personal_named"] == 1
    assert out["warnings"] == []
    assert sorted(p.name for p in data_dir.iterdir()) == []     # a census writes nothing


def test_cli_census_works_before_setup(cli, tree):
    code, out = cli("scan", "--census", tree, tree / "nlp", data=False)
    assert code == 0, out
    assert [r["pdfs"] for r in out["data"]["roots"]] == [10, 4]


def test_cli_census_uses_the_data_folders_rules_and_default_roots(cli, tree, data_dir):
    write_json_atomic(data_dir / "state" / "rules.json", {"skip_folders": ["nlp"]})
    write_json_atomic(data_dir / "config.json", {"paper_folders": [str(tree)]})
    code, out = cli("scan", "--census")
    assert code == 0, out
    assert out["data"]["roots"][0]["root"] == fwd(tree) and out["data"]["roots"][0]["pdfs"] == 6


def test_cli_census_warns_about_a_missing_folder_and_bad_rules(cli, tree, tmp_path, data_dir):
    (data_dir / "state").mkdir()
    (data_dir / "state" / "rules.json").write_text("{oops", encoding="utf-8")
    code, out = cli("scan", "--census", tree, tmp_path / "nowhere")
    assert code == 0, out
    assert out["data"]["roots"][0]["pdfs"] == 10 and out["data"]["roots"][1]["exists"] is False
    assert any("nowhere" in w for w in out["warnings"]) and any("rules" in w for w in out["warnings"])


def test_cli_scan_usage_errors(cli, tree):
    code, out = cli("scan", tree)
    assert code == 2 and out["error"]["code"] == "USAGE" and "--census" in out["error"]["fix"]
    code, out = cli("scan", "--census")
    assert code == 2 and out["error"]["code"] == "USAGE"
    code, out = cli("scan", "--census", data=False)
    assert code == 2 and out["error"]["code"] == "USAGE"
