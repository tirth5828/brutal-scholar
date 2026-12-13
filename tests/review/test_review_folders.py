"""review start | status | list: the folder, its review.json, stages in order, and a fresh data folder."""
import json
import os
import time
from pathlib import Path

import pytest

from rvkit import docx, draft_pdf


def _sha(p):
    import hashlib
    return hashlib.sha1(Path(p).read_bytes()).hexdigest()


def test_review_on_an_empty_data_folder(cli, data_dir):
    code, out = cli("review", "list")
    assert code == 0 and out["data"] == {"reviews": [], "total": 0}
    code, out = cli("review", "list", "--draft", "paper.pdf")
    assert code == 0 and out["data"]["total"] == 0
    for action in ("status", "assemble", "integrity"):
        code, out = cli("review", action, "no-such-draft/2026-01-01")
        assert code == 1 and out["ok"] is False and out["error"]["code"] == "NOT_FOUND", action
        assert "review list" in out["error"]["fix"]
    assert list(data_dir.iterdir()) == []            # nothing was created by looking


def test_start_reads_a_pdf_in_a_spaced_non_ascii_folder_and_never_touches_it(cli, data_dir, drafts):
    pdf = draft_pdf(drafts / "Sparse Attention Draft.pdf")
    before = (_sha(pdf), os.stat(pdf).st_mtime_ns)
    code, out = cli("review", "start", "--draft", pdf, "--venue", "iclr", "--year", 2026, "--track", "main")
    assert code == 0, out
    d = out["data"]
    rdir = Path(d["dir"])
    assert rdir.parent.name == "sparse-attention-draft-pdf"          # records.slug of the full file name
    assert rdir.parent.parent == data_dir / "reviews"
    meta = json.loads((rdir / "review.json").read_text(encoding="utf-8"))
    assert meta["venue"] == {"key": "iclr", "year": 2026, "track": "main"}
    assert meta["embargo"] is False and meta["previous"] is None and meta["format"] == "pdf"
    assert meta["draft"].endswith("My Drafts Ü/Sparse Attention Draft.pdf") and meta["pdf"] == meta["draft"]
    assert meta["created"] and meta["pages"] == 5
    text = (rdir / "draft.md").read_text(encoding="utf-8")
    assert "<!-- page 1 -->" in text and "<!-- page 5 -->" in text and "Sparse Attention with Learned" in text
    assert d["next"] == "integrity" and d["next_skill"] == "brutal-scholar:integrity-scan"
    assert (_sha(pdf), os.stat(pdf).st_mtime_ns) == before
    assert sorted(p.name for p in drafts.iterdir()) == ["Sparse Attention Draft.pdf"]


def test_a_second_review_the_same_day_is_dash_two_and_links_the_first(paths, drafts):
    from brutal_scholar import review
    pdf = draft_pdf(drafts / "paper.pdf")
    first = review.start(paths, draft=str(pdf), venue="iclr", year=2026, date="2026-12-13")
    second = review.start(paths, draft=str(pdf), venue="iclr", year=2026, date="2026-12-13")
    third = review.start(paths, draft=str(pdf), venue="neurips", year=2026, date="2026-12-14")
    assert Path(first["dir"]).name == "2026-12-13" and Path(second["dir"]).name == "2026-12-13-2"
    assert first["previous"] is None
    assert second["previous"] == "paper-pdf/2026-12-13"
    assert third["previous"] == "paper-pdf/2026-12-13-2"
    assert Path(second["previous_dir"]) == Path(first["dir"])
    assert "diff" in [s["name"] for s in second["stages"]] and "diff" not in [s["name"] for s in first["stages"]]
    assert first["skipped"] == ["diff"]
    listed = review.list_reviews(paths)
    assert [r["id"] for r in listed["reviews"]] == ["paper-pdf/2026-12-13", "paper-pdf/2026-12-13-2",
                                                    "paper-pdf/2026-12-14"]
    assert review.list_reviews(paths, "paper.pdf")["total"] == 3
    assert review.list_reviews(paths, "other.pdf")["total"] == 0


def test_submission_folders_beside_reviews_are_ignored(paths, drafts):
    from brutal_scholar import review
    pdf = draft_pdf(drafts / "paper.pdf")
    first = review.start(paths, draft=str(pdf), venue="iclr", year=2026, date="2026-12-13")
    sub = paths.reviews / "paper-pdf" / "submission-2026-12-14"
    sub.mkdir()
    (sub / "package.md").write_text("x", encoding="utf-8")
    assert [r["id"] for r in review.list_reviews(paths)["reviews"]] == ["paper-pdf/2026-12-13"]
    assert review.find_review(paths, "paper-pdf") == Path(first["dir"]).resolve()
    with pytest.raises(Exception) as exc:
        review.find_review(paths, "paper-pdf/submission-2026-12-14")
    assert getattr(exc.value, "code", "") == "NOT_FOUND"
    second = review.start(paths, draft=str(pdf), venue="iclr", year=2026, date="2026-12-15")
    assert second["previous"] == "paper-pdf/2026-12-13"


def test_word_and_markdown_drafts_are_read_with_a_warning(cli, drafts):
    md = drafts / "notes draft.md"
    md.write_text("# A Markdown Draft\n\nWe claim a result.\n", encoding="utf-8")
    code, out = cli("review", "start", "--draft", md, "--venue", "acl", "--year", 2026)
    assert code == 0 and any("Markdown draft" in w for w in out["warnings"])
    assert "We claim a result." in (Path(out["data"]["dir"]) / "draft.md").read_text(encoding="utf-8")
    assert Path(out["data"]["dir"]).parent.name == "notes-draft-md"

    word = docx(drafts / "word draft.docx", ["Title of the Word draft", [("Second page text", {"page_break_before": True})]])
    code, out = cli("review", "start", "--draft", word, "--venue", "acl", "--year", 2026)
    assert code == 0 and any("Word draft" in w for w in out["warnings"])
    text = (Path(out["data"]["dir"]) / "draft.md").read_text(encoding="utf-8")
    assert "<!-- page 1 -->\nTitle of the Word draft" in text and "<!-- page 2 -->\nSecond page text" in text


def test_a_word_file_with_entities_or_damage_is_refused(cli, drafts):
    evil = docx(drafts / "evil.docx", [], raw_body='<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>')
    code, out = cli("review", "start", "--draft", evil, "--venue", "acl", "--year", 2026)
    assert code == 1 and "entities" in out["error"]["message"]
    bad = drafts / "broken.docx"
    bad.write_bytes(b"not a zip")
    code, out = cli("review", "start", "--draft", bad, "--venue", "acl", "--year", 2026)
    assert code == 1 and out["error"]["fix"]


def test_usage_errors_are_one_json_object(cli, drafts):
    code, out = cli("review", "start", "--draft", drafts / "missing.pdf", "--venue", "iclr", "--year", 2026)
    assert code == 2 and out["error"]["code"] == "USAGE"
    other = drafts / "x.rtf"
    other.write_text("x", encoding="utf-8")
    code, out = cli("review", "start", "--draft", other, "--venue", "iclr", "--year", 2026)
    assert code == 2
    pdf = draft_pdf(drafts / "a.pdf")
    code, out = cli("review", "start", "--draft", pdf, "--venue", "iclr", "--year", 26)
    assert code == 2 and "year" in out["error"]["message"]


@pytest.mark.parametrize("bad", [r"\\evil-host\share\paper.pdf", "//evil-host/share/paper.pdf",
                                 r"\\?\C:\paper.pdf", r"\\.\pipe\x", "file://evil-host/share/p.pdf"])
def test_network_and_device_paths_are_refused_before_any_file_call(cli, monkeypatch, bad):
    from brutal_scholar import review
    touched = []
    real_exists, real_is_file, real_stat = Path.exists, Path.is_file, os.stat
    monkeypatch.setattr(Path, "exists", lambda self, *a, **k: touched.append(str(self)) or real_exists(self, *a, **k))
    monkeypatch.setattr(Path, "is_file", lambda self: touched.append(str(self)) or real_is_file(self))
    assert review.unsafe_path(bad)
    code, out = cli("review", "start", "--draft", bad, "--venue", "iclr", "--year", 2026)
    assert code == 2 and ("network" in out["error"]["message"] or "URL" in out["error"]["message"])
    for flag in ("--pdf", "--latex"):
        code, out = cli("review", "start", "--draft", "x.pdf", flag, bad, "--venue", "iclr", "--year", 2026)
        assert code == 2 and ("network" in out["error"]["message"] or "URL" in out["error"]["message"]), flag
    code, out = cli("review", "status", bad)
    assert code == 2 and "does not open" in out["error"]["message"]
    assert not any("evil-host" in t or "pipe" in t or t.startswith("\\\\") for t in touched)


def test_embargo_by_flag_or_by_the_data_folders_default(cli, data_dir, drafts):
    pdf = draft_pdf(drafts / "paper.pdf")
    code, out = cli("review", "start", "--draft", pdf, "--venue", "iclr", "--year", 2026, "--embargo")
    assert out["data"]["embargo"] is True
    (data_dir / "config.json").write_text(json.dumps({"review_embargo_default": True}), encoding="utf-8")
    code, out = cli("review", "start", "--draft", pdf, "--venue", "iclr", "--year", 2026)
    assert out["data"]["embargo"] is True and any("by default" in w for w in out["warnings"])


def _touch(path: Path, text: str = "x\n", t: float | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if t is not None:
        os.utime(path, (t, t))


def test_status_walks_the_stages_in_order_and_records_when_each_appeared(paths, drafts):
    from brutal_scholar import review
    pdf = draft_pdf(drafts / "paper.pdf")
    rdir = Path(review.start(paths, draft=str(pdf), venue="iclr", year=2026)["dir"])
    st = review.status(paths, rdir)
    assert [s["name"] for s in st["stages"]] == ["integrity", "manuscript", "venue-intel", "venue-check", "rubric",
                                                 "novelty", "audit", "language", "score", "salvage", "re-present",
                                                 "report"]
    assert st["next"] == "integrity" and not st["complete"] and st["draft_changed"] is False
    (rdir / "integrity.json").write_text("{}", encoding="utf-8")
    st = review.status(paths, rdir)
    assert st["stages"][0]["partial"] and st["next"] == "integrity"
    t = time.time() - 1000
    _touch(rdir / "integrity.md", t=t)
    _touch(rdir / "claims-ledger.md", t=t + 1)
    st = review.status(paths, rdir)
    assert st["next"] == "manuscript" and st["stages"][1]["partial"] and st["stages"][1]["missing"] == ["anonymized.md"]
    _touch(rdir / "anonymized.md", t=t + 2)
    st = review.status(paths, rdir)
    assert st["next"] == "venue-intel" and st["next_skill"] == "brutal-scholar:venue-intel"
    meta = json.loads((rdir / "review.json").read_text(encoding="utf-8"))
    assert set(meta["stages"]) == {"integrity", "manuscript"}
    # a stage done out of order does not hide an earlier missing one
    _touch(rdir / "rubric.md", t=t + 3)
    assert review.status(paths, rdir)["next"] == "venue-intel"
    for i, name in enumerate(["venue-brief.md", "venue-check.md", "novelty.md", "issues.md", "language.md",
                              "language.patch", "scorecard.md", "salvage.md", "represented/framing-1.md",
                              "disclosure-log.md"]):
        _touch(rdir / name, t=t + 10 + i)
    st = review.status(paths, rdir)
    assert st["next"] == "report" and st["next_skill"] == "brutal-scholar review assemble"
    assert "rubric" in st["stale"]                    # it ran before venue-check, which comes earlier
    _touch(rdir / "report.md", t=t + 100)
    st = review.status(paths, rdir)
    assert st["complete"] and st["next"] is None
    _touch(rdir / "language.md", t=t + 200)           # a stage rerun after the report
    st = review.status(paths, rdir)
    assert st["next"] == "report" and "report" in st["stale"]
    # deleting an artifact takes the stage out of review.json again
    (rdir / "novelty.md").unlink()
    st = review.status(paths, rdir)
    assert st["next"] == "novelty"
    assert "novelty" not in json.loads((rdir / "review.json").read_text(encoding="utf-8"))["stages"]


def test_status_says_when_the_draft_changed(cli, drafts):
    pdf = draft_pdf(drafts / "paper.pdf")
    code, out = cli("review", "start", "--draft", pdf, "--venue", "iclr", "--year", 2026)
    rid = out["data"]["id"]
    draft_pdf(pdf, title="A Different Title Entirely")
    code, out = cli("review", "status", rid)
    assert code == 0 and out["data"]["draft_changed"] is True and any("changed" in w for w in out["warnings"])
    code, by_slug = cli("review", "status", "paper-pdf")
    assert by_slug["data"]["id"] == rid


@pytest.mark.parametrize("venue,track", [("ICLR", ""), ("Neural Information Processing Systems", ""),
                                         ("iclr", "Datasets and Benchmarks"), ("iclr_2026", ""), ("a" * 41, ""),
                                         ("", "")])
def test_venue_and_track_must_be_keys_from_venue_find(cli, drafts, venue, track):
    pdf = draft_pdf(drafts / "paper.pdf")
    code, out = cli("review", "start", "--draft", pdf, "--venue", venue, "--year", 2026, "--track", track)
    assert code == 2 and out["error"]["code"] == "USAGE"
    assert "venue find" in out["error"]["fix"] or "--track" in out["error"]["fix"]


def test_a_canonical_key_and_slug_track_are_accepted(cli, drafts):
    pdf = draft_pdf(drafts / "paper.pdf")
    code, out = cli("review", "start", "--draft", pdf, "--venue", "nips", "--year", 2026,
                    "--track", "datasets-benchmarks")
    assert code == 0 and out["data"]["venue"] == {"key": "nips", "year": 2026, "track": "datasets-benchmarks"}


def test_the_orchestrators_stage_table_names_the_files_review_status_checks():
    """Each row's done-condition is exactly the stage's artifacts: the audit is done when issues.md exists."""
    import re
    from pathlib import Path

    from brutal_scholar.review import STAGES
    skill = (Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "brutal-paper-review"
             / "SKILL.md").read_text(encoding="utf-8")
    rows = {m.group(1): m.group(2) for m in re.finditer(r"^\| `([a-z-]+)` \| [^|]+ \| ([^|]+) \|$", skill, re.M)}
    for stage in STAGES:
        if stage.name == "report":
            continue
        named = set(re.findall(r"`([^`]+)`", re.sub(r"\([^)]*\)", "", rows[stage.name])))
        assert named == set(stage.artifacts), stage.name
    assert "panel-round1.json" in rows["audit"] and "working files" in rows["audit"]
