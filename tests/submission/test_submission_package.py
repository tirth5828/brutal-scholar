"""The submission package: start, check and build on plain files (workstream H)."""
import json
import os
import re
from pathlib import Path

import pytest

SRC = "https://venue.example/2027/submit"


def _write(folder, name, obj):
    Path(folder, name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def draft(tmp_path):
    d = tmp_path / "drafts"
    d.mkdir()
    pdf = d / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 not really a pdf\n")
    return pdf


def requirements():
    return [
        {"id": "title", "kind": "field", "label": "Title", "required": True, "limit": "", "source": SRC},
        {"id": "abstract", "kind": "field", "label": "Abstract", "required": True, "limit": "250 words",
         "source": SRC},
        {"id": "keywords", "kind": "field", "label": "Keywords", "required": True, "limit": "up to 5 keywords",
         "source": SRC},
        {"id": "pdf", "kind": "file", "label": "Paper PDF", "required": True, "limit": "50 MB", "source": SRC},
        {"id": "supp", "kind": "file", "label": "Supplementary material", "required": False, "limit": "100 MB",
         "source": SRC},
        {"id": "code", "kind": "checklist", "label": "Is the code released?", "required": True, "limit": "",
         "source": SRC},
        {"id": "llm", "kind": "declaration", "label": "LLM use statement", "required": True, "limit": "",
         "source": SRC},
        {"id": "conflicts", "kind": "declaration", "label": "Conflicts of interest", "required": True,
         "limit": "", "source": SRC},
    ]


def rules(hard_fail=False):
    out = [{"rule": "Main text at most 9 pages", "status": "pass", "hard": True, "source": SRC},
           {"rule": "Anonymised: no author names", "status": "unclear", "hard": True, "source": SRC,
            "note": "An acknowledgement names a grant."}]
    if hard_fail:
        out.append({"rule": "Uses the official template", "status": "fail", "hard": True, "source": SRC})
    return out


def fields(draft):
    return [
        {"id": "title", "value": "Graphs of Agents", "status": "filled"},
        {"id": "abstract", "value": " ".join(["word"] * 120), "status": "filled"},
        {"id": "keywords", "value": ["graphs", "agents", "contagion"], "status": "filled"},
        {"id": "pdf", "value": str(draft), "status": "filled"},
        {"id": "supp", "value": None, "status": "unfilled", "note": "No supplementary file in the draft folder."},
        {"id": "code", "value": {"answer": "Yes", "justification": "Code is linked in Section 5."},
         "status": "filled"},
        {"id": "llm", "value": "An LLM was used to polish the language only.", "status": "filled"},
        {"id": "conflicts", "value": None, "status": "unfilled", "note": "The draft does not list conflicts."},
    ]


def start(cli, draft, *extra):
    code, out = cli("submission", "start", str(draft), "--venue", "iclr", "--year", "2027", *extra)
    assert code == 0, out
    return Path(out["data"]["dir"]), out["data"]


def ready_folder(cli, draft, *, reqs=None, check=None, flds=None):
    folder, _ = start(cli, draft)
    _write(folder, "requirements.json", requirements() if reqs is None else reqs)
    _write(folder, "check.json", rules() if check is None else check)
    _write(folder, "fields.json", fields(draft) if flds is None else flds)
    return folder


def not_filled(text):
    return text.split("## Not filled: what is left for you", 1)[1]


# -- start -------------------------------------------------------------------------------------------

def test_start_makes_the_folder_and_never_touches_the_draft(cli, data_dir, draft):
    before = (draft.read_bytes(), os.stat(draft).st_mtime_ns)
    folder, data = start(cli, draft)
    assert folder.parent == (data_dir / "reviews" / "paper-pdf").resolve()
    assert re.fullmatch(r"submission-\d{4}-\d{2}-\d{2}", folder.name)
    meta = json.loads((folder / "submission.json").read_text(encoding="utf-8"))
    assert meta["draft"] == str(draft.resolve()) and meta["venue"] == "iclr" and meta["year"] == 2027
    assert meta["track"] == "" and meta["created"] and meta["overrides"] == []
    assert Path(meta["brief"]["path"]) == data_dir.resolve() / "venues" / "iclr" / "2027" / "brief.md"
    assert meta["brief"]["exists"] is False
    assert set(data["inputs"]) == {"requirements.json", "check.json", "fields.json"}
    assert (draft.read_bytes(), os.stat(draft).st_mtime_ns) == before
    assert sorted(p.name for p in draft.parent.iterdir()) == ["paper.pdf"]


def test_a_second_start_on_the_same_day_gets_a_numbered_folder(cli, draft):
    first, _ = start(cli, draft)
    second, _ = start(cli, draft)
    assert second.parent == first.parent and second.name == first.name + "-2"


def test_start_finds_the_venue_brief_of_the_track(cli, data_dir, draft):
    brief = data_dir / "venues" / "iclr" / "2027-main" / "brief.md"
    brief.parent.mkdir(parents=True)
    brief.write_text("# brief\n", encoding="utf-8")
    _, data = start(cli, draft, "--track", "main")
    assert data["track"] == "main" and data["brief"] == {"path": str(brief.resolve()), "exists": True}


def test_start_joins_the_review_folder_named_by_the_draft_stem(cli, data_dir, draft):
    (data_dir / "reviews" / "paper" / "2026-12-13").mkdir(parents=True)
    folder, _ = start(cli, draft)
    assert folder.parent.name == "paper"


def test_start_refuses_a_missing_draft_and_a_bad_venue_key(cli, tmp_path, draft):
    code, out = cli("submission", "start", str(tmp_path / "nope.pdf"), "--venue", "iclr", "--year", "2027")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND" and out["error"]["fix"]
    code, out = cli("submission", "start", str(draft), "--venue", "../etc", "--year", "2027")
    assert code == 2 and out["error"]["fix"]


def test_start_without_a_data_folder_routes_to_setup(cli, draft):
    code, out = cli("submission", "start", str(draft), "--venue", "iclr", "--year", "2027", data=False)
    assert code == 3 and out["error"]["code"] == "NOT_SET_UP"


# -- Review Focus 1 -----------------------------------------------------------------------------------

def test_submission_on_an_empty_data_folder(cli, data_dir, draft):
    assert list(data_dir.iterdir()) == []
    folder, data = start(cli, draft)
    assert data["brief"]["exists"] is False
    code, out = cli("submission", "check", str(folder))
    assert code == 0
    check = out["data"]
    assert check["ready"] is False and check["complete"] is False
    assert check["missing_inputs"] == ["requirements.json", "check.json", "fields.json"]
    assert len(check["reasons"]) == 3 and check["left"] == [] and check["package"] is None
    code, out = cli("submission", "build", str(folder))
    assert code == 1 and out["error"]["code"] == "NOT_READY"
    assert "requirements.json" in out["error"]["message"] and "submission check" in out["error"]["fix"]
    assert not (folder / "package.md").exists()


# -- check ----------------------------------------------------------------------------------------------

def test_check_is_ready_and_lists_unclear_rules_and_what_is_left(cli, draft):
    folder = ready_folder(cli, draft)
    code, out = cli("submission", "check", str(folder))
    data = out["data"]
    assert code == 0 and data["ready"] is True and data["complete"] is False and data["reasons"] == []
    assert [r["rule"] for r in data["unclear"]] == ["Anonymised: no author names"]
    assert data["failed_hard"] == [] and data["missing_inputs"] == []
    assert [(x["id"], x["required"]) for x in data["left"]] == [("conflicts", True), ("supp", False)]
    assert data["counts"]["rules"] == {"pass": 1, "fail": 0, "unclear": 1}


def test_check_reports_a_failed_hard_rule_without_failing(cli, draft):
    folder = ready_folder(cli, draft, check=rules(hard_fail=True))
    code, out = cli("submission", "check", str(folder))
    assert code == 0 and out["data"]["ready"] is False
    assert out["data"]["failed_hard"][0]["rule"] == "Uses the official template"
    assert any("hard rule failed" in r for r in out["data"]["reasons"])


def test_check_reports_broken_inputs(cli, draft):
    folder, _ = start(cli, draft)
    (folder / "requirements.json").write_text("[{not json", encoding="utf-8")
    _write(folder, "check.json", [{"rule": "Page limit", "status": "maybe", "hard": True, "source": SRC},
                                  {"rule": "Template", "status": "pass", "source": SRC}])
    _write(folder, "fields.json", [{"id": "a", "value": "x"}, {"id": "a", "value": "y"}])
    code, out = cli("submission", "check", str(folder))
    problems = " | ".join(out["data"]["problems"])
    assert code == 0 and out["data"]["ready"] is False
    assert "requirements.json does not parse" in problems
    assert "status 'maybe'" in problems and "hard must be true or false" in problems
    assert "'a' appears twice" in problems


def test_check_reports_bad_requirements(cli, draft):
    folder = ready_folder(cli, draft, reqs=[
        {"id": "title", "kind": "field", "label": "Title", "required": True, "source": SRC},
        {"id": "title", "kind": "field", "label": "Again", "required": True, "source": SRC},
        {"id": "video", "kind": "movie", "label": "Video", "required": False, "source": SRC},
        {"kind": "field", "label": "No id"}], check=rules(), flds=[])
    code, out = cli("submission", "check", str(folder))
    problems = " | ".join(out["data"]["problems"])
    assert "'title' appears twice" in problems and "kind 'movie'" in problems and "has no id" in problems


def test_an_empty_checklist_means_the_checklist_has_not_run(cli, draft):
    folder = ready_folder(cli, draft, check=[])
    _, out = cli("submission", "check", str(folder))
    assert out["data"]["ready"] is False
    assert any("checklist has not run" in r for r in out["data"]["reasons"])


def test_check_finds_the_folder_by_a_path_under_reviews(cli, draft):
    folder = ready_folder(cli, draft)
    code, out = cli("submission", "check", f"{folder.parent.name}/{folder.name}")
    assert code == 0 and Path(out["data"]["dir"]) == folder
    code, out = cli("submission", "check", "no-such-folder")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND" and "submission start" in out["error"]["fix"]


# -- build ----------------------------------------------------------------------------------------------

def test_every_requirement_appears_exactly_once_in_order(cli, draft):
    folder = ready_folder(cli, draft)
    code, out = cli("submission", "build", str(folder))
    assert code == 0, out
    text = (folder / "package.md").read_text(encoding="utf-8")
    headings = re.findall(r"(?m)^### (\d+)\. (.+)$", text)
    assert [h[1] for h in headings] == [r["label"] for r in requirements()]
    assert [int(h[0]) for h in headings] == list(range(1, 9))
    for r in requirements():
        assert text.count(f"`{r['id']}` · {r['kind']}") == 1
    assert text.index("## Submission checklist") < text.index("## Requirements") \
        < text.index("## Not filled: what is left for you")
    assert text.endswith("\n") and "\r" not in text


def test_the_package_header_and_values_are_ready_to_paste(cli, draft):
    folder = ready_folder(cli, draft)
    cli("submission", "build", str(folder))
    text = (folder / "package.md").read_text(encoding="utf-8")
    head = text.split("## Submission checklist")[0]
    assert str(draft.resolve()) in head and "`iclr`, year 2027" in head and "Built: " in head
    assert "brief.md` (not found)" in head and f"<{SRC}>" in head
    assert "```text\nGraphs of Agents\n```" in text
    assert "```text\ngraphs\nagents\ncontagion\n```" in text
    assert "Answer: **Yes**" in text and "Code is linked in Section 5." in text
    assert f"- `{draft.resolve()}`: found" in text
    assert "3 items, 3 words" in text and "120 words" in text


def test_a_missing_required_field_ends_up_in_not_filled(cli, draft):
    flds = [f for f in fields(draft) if f["id"] != "title"]
    folder = ready_folder(cli, draft, flds=flds)
    code, out = cli("submission", "build", str(folder))
    assert code == 0
    left = {x["id"]: x for x in out["data"]["left"]}
    assert left["title"]["required"] is True and left["title"]["reasons"] == ["no value was written for it"]
    assert left["conflicts"]["note"] == "The draft does not list conflicts."
    rest = not_filled((folder / "package.md").read_text(encoding="utf-8"))
    required, optional = rest.split("Optional:")
    assert "**Title** (`title`, section 1): no value was written for it." in required
    assert "**Conflicts of interest** (`conflicts`, section 8): not filled. Note: The draft does not list" in required
    assert "**Supplementary material** (`supp`" in optional
    assert "Rules marked unclear, to check yourself:" in rest and "Anonymised: no author names" in rest


def test_a_failed_hard_rule_stops_build_without_override(cli, draft):
    folder = ready_folder(cli, draft, check=rules(hard_fail=True))
    code, out = cli("submission", "build", str(folder))
    assert code == 1 and out["error"]["code"] == "HARD_RULE_FAILED"
    assert "Uses the official template" in out["error"]["message"]
    assert "--override" in out["error"]["fix"] and "venue-check" in out["error"]["fix"]
    assert not (folder / "package.md").exists()
    meta = json.loads((folder / "submission.json").read_text(encoding="utf-8"))
    assert meta["overrides"] == [] and "built" not in meta


def test_a_failed_hard_rule_builds_with_override_and_is_recorded(cli, draft):
    folder = ready_folder(cli, draft, check=rules(hard_fail=True))
    code, out = cli("submission", "build", str(folder), "--override")
    assert code == 0, out
    record = out["data"]["override"]
    assert record["rules"] == ["Uses the official template"] and record["at"]
    meta = json.loads((folder / "submission.json").read_text(encoding="utf-8"))
    assert meta["overrides"] == [record] and meta["built"]
    text = (folder / "package.md").read_text(encoding="utf-8")
    assert "**Built with `--override`.**" in text
    assert "- [ ] Uses the official template (hard;" in not_filled(text)
    code, out = cli("submission", "check", str(folder))
    assert out["data"]["ready"] is False and out["data"]["override"] == record


def test_override_when_nothing_failed_records_nothing(cli, draft):
    folder = ready_folder(cli, draft)
    code, out = cli("submission", "build", str(folder), "--override")
    assert code == 0 and out["data"]["override"] is None
    assert any("--override was not needed" in w for w in out["warnings"])
    assert json.loads((folder / "submission.json").read_text(encoding="utf-8"))["overrides"] == []


def test_a_word_limit_breach_is_flagged(cli, draft):
    flds = fields(draft)
    flds[1]["value"] = " ".join(["word"] * 300)
    folder = ready_folder(cli, draft, flds=flds)
    code, out = cli("submission", "build", str(folder))
    left = {x["id"]: x for x in out["data"]["left"]}
    assert left["abstract"]["reasons"] == ["over the limit: 300 words, the limit is 250 words"]
    assert out["data"]["counts"]["over_limit"] == 1
    text = (folder / "package.md").read_text(encoding="utf-8")
    section = text.split("### 2. Abstract")[1].split("### 3.")[0]
    assert "**Left for you:** over the limit: 300 words" in section and "```text\nword word" in section
    assert "**Abstract** (`abstract`, section 2): over the limit" in not_filled(text)


def test_character_and_item_limits_are_checked(cli, draft):
    reqs = requirements()
    reqs[0]["limit"] = "max 10 characters"
    flds = fields(draft)
    flds[2]["value"] = ["a", "b", "c", "d", "e", "f"]
    folder = ready_folder(cli, draft, reqs=reqs, flds=flds)
    _, out = cli("submission", "build", str(folder))
    left = {x["id"]: x["reasons"] for x in out["data"]["left"]}
    assert left["title"] == ["over the limit: 16 characters, the limit is 10 characters"]
    assert left["keywords"] == ["over the limit: 6 items, the limit is 5 keywords"]


def test_a_missing_upload_file_is_flagged(cli, draft):
    flds = fields(draft)
    flds[4] = {"id": "supp", "value": "supplement.zip", "status": "filled"}
    folder = ready_folder(cli, draft, flds=flds)
    code, out = cli("submission", "build", str(folder))
    expected = draft.parent / "supplement.zip"
    left = {x["id"]: x for x in out["data"]["left"]}
    assert left["supp"]["reasons"] == [f"file not found: {expected}"]
    assert out["data"]["counts"]["files_missing"] == 1
    text = (folder / "package.md").read_text(encoding="utf-8")
    assert f"- `{expected}`: **not found**" in text
    assert f"(`supp`, section 5): file not found: {expected}." in not_filled(text)


def test_a_file_over_its_size_limit_is_flagged(cli, draft):
    big = draft.parent / "supp.zip"
    big.write_bytes(b"0" * 2000)
    reqs = requirements()
    reqs[4]["limit"] = "1 KB"
    flds = fields(draft)
    flds[4] = {"id": "supp", "value": str(big), "status": "filled"}
    folder = ready_folder(cli, draft, reqs=reqs, flds=flds)
    _, out = cli("submission", "build", str(folder))
    left = {x["id"]: x["reasons"] for x in out["data"]["left"]}
    assert left["supp"] == ["supp.zip is 2.0 KB, over the 1 KB limit"]


def test_spaced_and_non_ascii_draft_paths_work(cli, data_dir, tmp_path):
    folder_of_drafts = tmp_path / "my drafts" / "Ünïcode café"
    folder_of_drafts.mkdir(parents=True)
    draft = folder_of_drafts / "Ünïcode paper v2.pdf"
    draft.write_bytes(b"%PDF-1.4\n")
    folder, data = start(cli, draft)
    assert folder.parent.name == "unicode-paper-v2-pdf" and folder.parent.name.isascii()
    assert data["draft"] == str(draft.resolve())
    flds = fields(draft)
    flds[4] = {"id": "supp", "value": "données supp.zip", "status": "filled"}
    _write(folder, "requirements.json", requirements())
    _write(folder, "check.json", rules())
    _write(folder, "fields.json", flds)
    code, out = cli("submission", "build", str(folder))
    assert code == 0, out
    text = (folder / "package.md").read_text(encoding="utf-8")
    assert "# Submission package: Ünïcode paper v2.pdf for iclr 2027" in text
    assert f"- `{draft.resolve()}`: found" in text
    assert f"file not found: {folder_of_drafts / 'données supp.zip'}" in text


def test_a_value_cannot_break_its_code_block_and_hidden_characters_are_removed(cli, draft):
    flds = fields(draft)
    flds[0]["value"] = "Graphs​ of ```Agents```"
    folder = ready_folder(cli, draft, flds=flds)
    _, out = cli("submission", "build", str(folder))
    assert any("1 invisible or control characters were removed" in w for w in out["warnings"])
    text = (folder / "package.md").read_text(encoding="utf-8")
    assert "````text\nGraphs of ```Agents```\n````" in text and "​" not in text


def test_a_field_marked_filled_but_empty_is_left(cli, draft):
    flds = fields(draft)
    flds[0] = {"id": "title", "value": "  ", "status": "filled"}
    flds.append({"id": "extra", "value": "not asked for"})
    folder = ready_folder(cli, draft, flds=flds)
    _, out = cli("submission", "build", str(folder))
    left = {x["id"]: x["reasons"] for x in out["data"]["left"]}
    assert left["title"] == ["marked filled, but the value is empty"]
    assert any("extra is not in requirements.json" in w for w in out["warnings"])
    assert "not asked for" not in (folder / "package.md").read_text(encoding="utf-8")


def test_a_complete_package_says_nothing_is_left(cli, draft):
    flds = fields(draft)
    flds[4] = {"id": "supp", "value": str(draft), "status": "filled"}
    flds[7] = {"id": "conflicts", "value": "None.", "status": "filled"}
    folder = ready_folder(cli, draft, flds=flds, check=[rules()[0]])
    _, out = cli("submission", "check", str(folder))
    assert out["data"]["ready"] is True and out["data"]["complete"] is True
    cli("submission", "build", str(folder))
    rest = not_filled((folder / "package.md").read_text(encoding="utf-8"))
    assert "Nothing: every requirement is filled and within its limit." in rest
