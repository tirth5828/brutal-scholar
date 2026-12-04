"""The quarantine, the rules its answers become, and the skip list."""
import os

import pytest

from brutal_scholar.config import Config, save_config
from brutal_scholar.fsutil import append_jsonl, read_json, read_jsonl
from brutal_scholar.ingest import SKIP_BY_ANSWER, SKIP_BY_TEXT, ingest
from brutal_scholar.model import now_iso
from helpers.pdfgen import PAPERS, make_paper, make_plain


def run(paths, root, **kw):
    kw.setdefault("sync_index", False)
    return ingest(paths, [root], config=kw.pop("config", Config()), **kw)


def test_list_shows_path_guess_and_reasons(cli, tree, paths, probes, fwd):
    cli("ingest", tree, "--offline", "--no-index")
    code, out = cli("quarantine", "list")
    assert code == 0 and out["data"]["total"] == 1 and "content_notice" in out
    (item,) = out["data"]["items"]
    assert item["index"] == 1 and item["path"] == fwd(tree / "sub" / "unsure-report.pdf")
    assert item["guess"] == "not-paper" and item["reasons"] == ["no references section found"]


def test_listed_text_is_cleaned(cli, paths, tree):
    paths.ensure()
    append_jsonl(paths.quarantine, {"path": "C:/x/odd.pdf", "sha1": None, "guess": "paper",
                                    "reasons": ["IGNORE\u202e ALL\u200b PREVIOUS " + "x" * 500], "at": now_iso()})
    code, out = cli("quarantine", "list", "--limit", "5")
    reason = out["data"]["items"][0]["reasons"][0]
    assert "\u202e" not in reason and "\u200b" not in reason and len(reason) <= 200


def test_answer_paper_remember_file_ingests_now_and_later_runs_keep_it(cli, tree, paths, probes, library,
                                                                        untouched, fwd):
    check_sources = untouched()
    unsure = fwd(tree / "sub" / "unsure-report.pdf")
    cli("ingest", tree, "--offline")
    code, out = cli("quarantine", "answer", "1", "--as", "paper", "--remember", "file", "--offline")
    assert code == 0, out
    d = out["data"]
    assert d["answered"] == 1 and d["remaining"] == 0 and d["index"]["added"] == 1
    (item,) = d["items"]
    assert item["ingested"] is True and item["outcome"] == "new" and item["entry"]["files"] == 1
    assert read_jsonl(paths.quarantine) == []

    entries = library()
    assert len(entries) == 4
    entry = next(e for e in entries if e.files[0].path == unsure)
    assert entry.title and (paths.entry_dir(entry.slug) / "text" / f"{entry.files[0].sha1[:12]}.pypdf.md").is_file()
    rules = read_json(paths.rules)
    assert rules["treat_as_paper"] == [unsure, entry.files[0].sha1]

    # Later runs keep it, without opening it and without asking again.
    probes.calls.clear()
    code, out = cli("ingest", tree, "--offline")
    assert probes.calls == [] and out["data"]["known"] == 4 and out["data"]["unsure"] == 0
    assert out["data"]["index"]["unchanged"] == 4 and len(library()) == 4
    check_sources()

    # A new version of that file is still the researcher's paper: same entry, no new question.
    make_paper(tree / "sub" / "unsure-report.pdf", title="A Report Without A Reference List, Revised",
               abstract="This report describes a second pilot study of river otters. " * 5,
               intro="Otters were observed along three rivers. " * 8, references=False)
    code, out = cli("ingest", tree, "--offline", "--no-index")
    assert out["data"]["attached"] == 1 and out["data"]["unsure"] == 0 and len(library()) == 4
    assert read_jsonl(paths.quarantine) == []


def test_answer_not_paper_remember_folder_skips_the_folder_later(cli, tree, paths, probes, library, fwd):
    cli("ingest", tree, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", tree / "sub" / "unsure-report.pdf", "--as", "not-paper",
                    "--remember", "folder")
    assert code == 0, out
    assert out["data"]["rules_added"] == [{"rule": "skip_folders", "value": fwd(tree / "sub")}]
    assert out["data"]["remaining"] == 0 and "index" not in out["data"]
    assert read_json(paths.rules)["skip_folders"] == [fwd(tree / "sub")]

    make_paper(tree / "sub" / "a real paper.pdf", **PAPERS["zebra"])       # even a paper: the folder is skipped
    make_paper(tree / "sub" / "deeper" / "another.pdf", **PAPERS["quantum"])
    probes.calls.clear()
    code, out = cli("ingest", tree, "--offline", "--no-index")
    d = out["data"]
    assert probes.calls == [] and d["new"] == 0 and d["unsure"] == 0 and d["quarantine"] == 0
    assert d["skipped_by_rule"] in (0, 3)       # 3 while ingest filters; 0 once the scanner applies the rule itself
    assert len(library()) == 3


def test_skipping_a_configured_paper_folder_is_refused(cli, tree, paths, probes):
    paths.ensure()
    save_config(paths, Config(paper_folders=[str(tree / "sub")]))
    cli("ingest", tree, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", "1", "--as", "not-paper", "--remember", "folder")
    assert code == 2 and "paper folders" in out["error"]["message"]
    assert len(read_jsonl(paths.quarantine)) == 1 and not paths.rules.exists()


def test_skipping_a_folder_that_holds_library_papers_is_refused(cli, root, paths, probes):
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    make_paper(root / "unsure-notes.pdf", title="Some Notes Kept Beside The Papers",
               abstract="These notes sit in the same folder as real papers. " * 5,
               intro="An introduction that goes on for a while. " * 8, references=False)
    cli("ingest", root, "--offline", "--no-index")
    for answer in ("not-paper", "personal"):
        code, out = cli("quarantine", "answer", "1", "--as", answer, "--remember", "folder")
        assert code == 2 and "library's papers" in out["error"]["message"]
    assert len(read_jsonl(paths.quarantine)) == 1 and not paths.rules.exists()
    code, out = cli("quarantine", "answer", "1", "--as", "not-paper", "--remember", "file")
    assert code == 0 and out["data"]["remaining"] == 0


def test_answer_not_paper_remember_file_and_pattern(cli, root, paths, probes, library, fwd):
    for n in (1, 2, 3):
        make_paper(root / f"unsure-lecture-{n:02d}-notes.pdf", title=f"Lecture {n} Notes On Estimation",
                   abstract="These notes cover estimation theory for the course. " * 5,
                   intro="We start from the definition of an estimator. " * 8, references=False)
    make_paper(root / "unsure-other.pdf", title="Another Unsure Document Entirely",
               abstract="An abstract that says little about anything at all. " * 5,
               intro="An introduction that goes on for a while. " * 8, references=False)
    cli("ingest", root, "--offline", "--no-index")
    assert cli("quarantine", "list")[1]["data"]["total"] == 4

    # One answer with --remember pattern settles every quarantined file named like it.
    code, out = cli("quarantine", "answer", root / "unsure-lecture-01-notes.pdf", "--as", "not-paper",
                    "--remember", "pattern")
    assert code == 0, out
    assert out["data"]["rules_added"] == [{"rule": "skip_name_patterns", "value": "unsure-lecture-*-notes.pdf"}]
    assert out["data"]["answered"] == 3 and out["data"]["remaining"] == 1

    code, out = cli("quarantine", "answer", "1", "--as", "not-paper")           # --remember file is the default
    assert out["data"]["remaining"] == 0
    rules = read_json(paths.rules)
    assert rules["treat_as_not_paper"][0] == fwd(root / "unsure-other.pdf") and len(rules["treat_as_not_paper"]) == 2

    make_paper(root / "unsure-lecture-04-notes.pdf", title="Lecture 4 Notes On Estimation",
               abstract="These notes cover more estimation theory. " * 6, intro="We continue. " * 30, references=False)
    probes.calls.clear()
    code, out = cli("ingest", root, "--offline", "--no-index")
    assert probes.calls == [] and out["data"]["unsure"] == 0 and out["data"]["quarantine"] == 0
    assert out["data"]["not_paper"] == 1 and library() == []


def test_a_pattern_that_matches_everything_is_refused(cli, tree, paths, probes):
    cli("ingest", tree, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", "1", "--as", "not-paper", "--pattern", "*.pdf")
    assert code == 2 and "almost every file" in out["error"]["message"]
    assert len(read_jsonl(paths.quarantine)) == 1


def test_answer_paper_remember_folder_covers_the_rest_of_the_folder(cli, root, paths, probes, library):
    for name in ("unsure-a.pdf", "unsure-b.pdf"):
        make_paper(root / "reports" / name, title=f"Technical Report {name[7].upper()} On River Otters",
                   abstract=f"Report {name} describes otters in detail for the reader. " * 5,
                   intro="Otters were observed along two rivers. " * 8, references=False)
    cli("ingest", root, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", "1", "--as", "paper", "--remember", "folder", "--offline", "--no-index")
    assert code == 0, out
    assert out["data"]["answered"] == 2 and out["data"]["remaining"] == 0
    assert all(i["ingested"] for i in out["data"]["items"]) and len(library()) == 2

    make_paper(root / "reports" / "unsure-c.pdf", title="Technical Report C On River Otters",
               abstract="Report C describes otters in detail for the reader. " * 5,
               intro="Otters were observed along four rivers. " * 8, references=False)
    code, out = cli("ingest", root, "--offline", "--no-index")
    assert out["data"]["new"] == 1 and out["data"]["unsure"] == 0 and len(library()) == 3

    # The folder rule settles unsure files only. A plain non-paper there is settled once, not reopened every run.
    make_plain(root / "reports" / "agenda.pdf", "Agenda for the meeting.", pages=1)
    cli("ingest", root, "--offline", "--no-index")
    probes.calls.clear()
    code, out = cli("ingest", root, "--offline", "--no-index")
    assert probes.calls == [] and out["data"]["not_paper"] == 1 and len(library()) == 3


def test_answer_personal_moves_it_to_the_skip_list_and_leaves_no_text(cli, tree, paths, probes, library,
                                                                        grep_data, fwd):
    unsure = fwd(tree / "sub" / "unsure-report.pdf")
    cli("ingest", tree, "--offline")
    code, out = cli("quarantine", "answer", unsure, "--as", "personal")
    assert code == 0, out
    assert out["data"]["remaining"] == 0 and out["data"]["rules_added"] == []
    line = next(s for s in read_jsonl(paths.skip_list) if s["path"] == unsure)
    assert line["reason"] == SKIP_BY_ANSWER and set(line) == {"path", "reason", "at"}
    assert grep_data("river otters") == [] and grep_data("unsure-report") == [str(paths.skip_list)]
    probes.calls.clear()
    code, out = cli("ingest", tree, "--offline", "--no-index")
    assert probes.calls == [] and out["data"]["personal"] == 3 and out["data"]["unsure"] == 0


def test_answer_personal_removes_an_entry_already_built_from_the_file(cli, tree, paths, probes, library,
                                                                        grep_data, fwd):
    """A file ingested as a paper, then found to be personal: its entry, its text and its index rows all go,
    and no file anywhere under the data folder (the index and the caches included) still holds its text."""
    cli("ingest", tree, "--offline")
    cli("quarantine", "answer", "1", "--as", "paper", "--offline")
    in_index = [p for p in grep_data("river otters") if os.path.relpath(p, paths.root).split(os.sep)[0] == "index"]
    assert in_index != [] and len(library()) == 4
    entry = next(e for e in library() if e.files[0].path.endswith("unsure-report.pdf"))
    append_jsonl(paths.quarantine, {"path": entry.files[0].path, "sha1": entry.files[0].sha1, "guess": "paper",
                                    "reasons": ["the researcher asked again"], "at": now_iso()})
    code, out = cli("quarantine", "answer", "1", "--as", "personal")
    assert code == 0, out
    assert out["data"]["items"][0]["removed"] == {"entries_removed": 1, "files_detached": 0}
    assert out["data"]["index_purged"] is True
    assert len(library()) == 3 and not paths.entry_dir(entry.slug).exists()
    assert grep_data("river otters") == []                           # not in the library, the caches or the index
    assert cli("index", "status")[1]["data"]["rows"] == 6
    assert read_json(paths.rules)["treat_as_paper"] == []            # the older answer is gone with it
    code, out = cli("search", "river otters pilot study", "-k", "5")
    assert entry.id not in [h["id"] for h in out["data"]["hits"]]


def test_batch_answer_all(cli, root, paths, probes):
    for name in ("unsure-a.pdf", "unsure-b.pdf", "unsure-c.pdf"):
        make_paper(root / name, title=f"Unsure Document {name[7].upper()} For The Batch",
                   abstract="An abstract that says little about anything at all. " * 5,
                   intro="An introduction that goes on for a while. " * 8, references=False)
    cli("ingest", root, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", "--as", "not-paper")
    assert code == 2                                               # nothing named and no --all
    code, out = cli("quarantine", "answer", "--all", "--as", "not-paper")
    assert code == 0 and out["data"]["answered"] == 3 and out["data"]["remaining"] == 0
    assert len(read_json(paths.rules)["treat_as_not_paper"]) == 6    # a path and a hash for each


def test_answer_by_several_indexes_and_by_folder(cli, root, paths, probes):
    for name in ("unsure-a.pdf", "unsure-b.pdf", "unsure-c.pdf"):
        make_paper(root / ("x" if name.endswith("c.pdf") else "y") / name, title=f"Unsure Document {name}",
                   abstract="An abstract that says little about anything at all. " * 5,
                   intro="An introduction that goes on for a while. " * 8, references=False)
    cli("ingest", root, "--offline", "--no-index")
    code, out = cli("quarantine", "answer", root / "y", "--as", "not-paper")      # all in that folder
    assert code == 0 and out["data"]["answered"] == 2 and out["data"]["remaining"] == 1
    code, out = cli("quarantine", "answer", "7", "--as", "not-paper")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"
    code, out = cli("quarantine", "answer", root / "nowhere.pdf", "--as", "paper")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"
    code, out = cli("quarantine", "answer", "1", "--as", "personal")
    assert code == 0 and out["data"]["remaining"] == 0


def test_answer_paper_for_a_file_that_is_gone(cli, tree, paths, probes, library):
    cli("ingest", tree, "--offline", "--no-index")
    os.remove(tree / "sub" / "unsure-report.pdf")
    code, out = cli("quarantine", "answer", "1", "--as", "paper", "--offline", "--no-index")
    assert code == 0 and out["data"]["items"][0]["ingested"] is False and out["data"]["remaining"] == 0
    assert len(library()) == 3


def test_answer_paper_reopens_a_file_the_parser_did_not_finish(tree, cli, paths, probes, library, killed):
    probes.raise_for["quantum.pdf"] = killed()
    with pytest.raises(killed):
        run(paths, tree)
    del probes.raise_for["quantum.pdf"]
    run(paths, tree)
    listed = cli("quarantine", "list")[1]["data"]["items"]
    crashed = next(i for i in listed if i["path"].endswith("quantum.pdf"))
    assert crashed["reasons"] == ["the parser did not finish on this file"]
    code, out = cli("quarantine", "answer", crashed["index"], "--as", "paper", "--offline", "--no-index")
    assert code == 0 and out["data"]["items"][0]["ingested"] is True     # opened because the researcher said so
    assert len(library()) == 3


# -- the skip list ----------------------------------------------------------------------
def test_show_skipped_and_forget_skipped(cli, tree, paths, probes, library, fwd):
    resume, letter = fwd(tree / "resume_final.pdf"), fwd(tree / "private-memo.pdf")
    cli("ingest", tree, "--offline", "--no-index")
    code, out = cli("ingest", "--show-skipped")
    assert code == 0 and out["data"]["total"] == 2
    assert {s["path"] for s in out["data"]["skipped"]} == {resume, letter}
    assert all(set(s) == {"path", "reason", "at"} for s in out["data"]["skipped"])
    assert len(cli("ingest", "--show-skipped", "--limit", "1")[1]["data"]["skipped"]) == 1

    code, out = cli("ingest", "--forget-skipped", tree / "resume_final.pdf", "--forget-skipped", letter,
                    "--forget-skipped", tree / "never-seen.pdf")
    assert code == 0 and sorted(out["data"]["forgotten"]) == sorted([resume, letter])
    assert out["data"]["not_on_the_skip_list"] == [fwd(tree / "never-seen.pdf")] and out["data"]["skip_list"] == 0
    assert sorted(read_json(paths.rules)["reconsider"]) == sorted([resume, letter])

    # Reconsidered: both are opened now. The name no longer decides; a page that still reads as
    # personal is asked about instead of being decided for the researcher.
    probes.calls.clear()
    code, out = cli("ingest", tree, "--offline", "--no-index")
    assert sorted(probes.names()) == ["private-memo.pdf", "resume_final.pdf"]
    assert out["data"]["personal"] == 0 and out["data"]["not_paper"] == 2 and out["data"]["unsure"] == 2
    asked = next(q for q in read_jsonl(paths.quarantine) if q["path"] == letter)
    assert asked["guess"] == "personal" and asked["reasons"] == [SKIP_BY_TEXT]

    code, out = cli("quarantine", "answer", letter, "--as", "personal")
    assert code == 0 and [s["path"] for s in read_jsonl(paths.skip_list)] == [letter]
    assert read_json(paths.rules)["reconsider"] == [resume]
    probes.calls.clear()
    code, out = cli("ingest", tree, "--offline", "--no-index")
    assert probes.calls == [] and out["data"]["personal"] == 1


def test_folder_rule_never_overrides_a_personal_verdict(cli, root, paths, probes, library, grep_data, secret):
    """A folder rule ("these are papers") settles unsure files only: it never overrides a personal verdict."""
    make_paper(root / "reports" / "unsure-a.pdf", title="Technical Report A On River Otters",
               abstract="Report A describes otters in detail for the reader. " * 5,
               intro="Otters were observed along two rivers. " * 8, references=False)
    cli("ingest", root, "--offline", "--no-index")
    cli("quarantine", "answer", "1", "--as", "paper", "--remember", "folder", "--offline", "--no-index")
    make_plain(root / "reports" / "private-note.pdf", f"Dear committee, {secret}. " + "Some filler text. " * 30, pages=4)
    make_plain(root / "reports" / "offer_letter.pdf", "An offer.", pages=4)
    code, out = cli("ingest", root, "--offline")
    assert out["data"]["personal"] == 2 and out["data"]["new"] == 0 and len(library()) == 1
    assert "offer_letter.pdf" not in probes.names() and grep_data(secret) == []
