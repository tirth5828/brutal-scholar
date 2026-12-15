"""The journal, the run lock, the path lists and the rules, on their own."""
import sys
import json
import os

import pytest

from brutal_scholar import rules as R
from brutal_scholar.errors import BSError, UsageError
from brutal_scholar.fsutil import read_jsonl
from brutal_scholar.journal import Journal, PathList, RunLock


# -- journal ------------------------------------------------------------------------------
def test_journal_states(tmp_path):
    j = Journal(tmp_path / "j.jsonl")
    assert j.begin_run() is False
    j.start("C:/a/One.pdf", 10, 100)
    assert Journal.unfinished(j.get("c:/A/one.pdf"))                 # names are compared without case
    j.probed("C:/a/One.pdf", 10, 100, "paper")
    assert not Journal.unfinished(j.get("C:/a/One.pdf"))
    j.done("C:/a/One.pdf", 10, 100, "paper", entry="e-1", sha1="ab" * 20)
    j.start("C:/a/two.pdf", 20, 200)

    again = Journal(tmp_path / "j.jsonl")                           # what the next run reads
    one, two = again.get("C:/a/one.pdf"), again.get("C:/a/two.pdf")
    assert one["ev"] == "done" and one["entry"] == "e-1" and Journal.same_file(one, 10, 100)
    assert not Journal.same_file(one, 11, 100) and not Journal.same_file(one, 10, 101)
    assert Journal.unfinished(two)
    assert again.begin_run() is True                                # the run before never wrote its end line
    again.end_run(complete=True)
    assert Journal(tmp_path / "j.jsonl").begin_run() is False


def test_a_stop_is_forgiven_once(tmp_path):
    j = Journal(tmp_path / "j.jsonl")
    j.start("C:/a.pdf", 1, 1)
    j.stop("C:/a.pdf", 1, 1)
    assert not Journal.unfinished(Journal(tmp_path / "j.jsonl").get("C:/a.pdf"))
    j.start("C:/a.pdf", 1, 1)
    j.stop("C:/a.pdf", 1, 1)
    assert Journal.unfinished(Journal(tmp_path / "j.jsonl").get("C:/a.pdf"))
    j.start("C:/a.pdf", 2, 2)                                       # the file changed: the count starts over
    j.stop("C:/a.pdf", 2, 2)
    assert not Journal.unfinished(j.get("C:/a.pdf"))


def test_a_run_ended_by_a_limit_is_resumed(tmp_path):
    j = Journal(tmp_path / "j.jsonl")
    j.begin_run()
    j.end_run(complete=False)
    assert Journal(tmp_path / "j.jsonl").begin_run() is True


def test_torn_last_line_is_dropped_and_repaired(tmp_path):
    f = tmp_path / "j.jsonl"
    j = Journal(f)
    j.done("C:/a.pdf", 1, 1, "paper", entry="e-1")
    with open(f, "a", encoding="utf-8", newline="\n") as fh:
        fh.write('{"ev": "start", "path": "C:/b.pd')                  # killed in the middle of a write
    j2 = Journal(f)
    assert j2.get("C:/a.pdf")["ev"] == "done" and j2.get("C:/b.pdf") is None
    j2.start("C:/c.pdf", 3, 3)                                       # the next line does not join the torn one
    assert [r["path"] for r in read_jsonl(f)] == ["C:/a.pdf", "C:/c.pdf"]


def test_readonly_journal_changes_nothing(tmp_path):
    f = tmp_path / "j.jsonl"
    f.write_text('{"ev": "done", "path": "C:/a.pdf", "size": 1, "mtime_ns": 1, "verdict": "paper"}\n{"ev": "sta',
                 encoding="utf-8")
    before = f.read_bytes()
    j = Journal(f, readonly=True)
    assert j.summary()["by_verdict"] == {"paper": 1} and f.read_bytes() == before


def test_compaction_keeps_the_last_line_per_path_and_drops_personal_files(tmp_path):
    f = tmp_path / "j.jsonl"
    j = Journal(f)
    j.begin_run()
    for i in range(60):
        for _ in range(3):                                           # the same files, run after run
            j.start(f"C:/p/{i}.pdf", i, i)
            j.probed(f"C:/p/{i}.pdf", i, i, "paper")
            j.done(f"C:/p/{i}.pdf", i, i, "paper", entry=f"e-{i}")
    j.done("C:/p/private.pdf", 5, 5, "personal")
    j.start("C:/p/crashed.pdf", 7, 7)
    assert len(read_jsonl(f)) > 500
    j.end_run(complete=True)
    lines = read_jsonl(f)
    assert len(lines) == 62                                          # 60 papers, the unfinished file, the run line
    assert "private" not in f.read_text(encoding="utf-8")
    k = Journal(f)
    assert len(k.state) == 61 and Journal.unfinished(k.get("C:/p/crashed.pdf")) and k.get("C:/p/3.pdf")["entry"] == "e-3"
    assert k.summary()["last_run"]["state"] == "finished"


def test_forget_drops_a_path(tmp_path):
    j = Journal(tmp_path / "j.jsonl")
    j.done("C:/a.pdf", 1, 1, "not-paper")
    j.forget("C:/A.PDF")
    assert Journal(tmp_path / "j.jsonl").get("C:/a.pdf") is None


# -- path lists -----------------------------------------------------------------------------
def test_path_list_holds_one_line_per_path(tmp_path):
    f = tmp_path / "q.jsonl"
    q = PathList(f)
    assert q.add({"path": "C:/a/x.pdf", "guess": "paper"}) is True
    assert q.add({"path": "c:/A/X.pdf", "guess": "unsure"}) is False       # the same file: listed once
    assert q.add({"path": "C:/a/x.pdf", "guess": "unsure"}, replace=True) is True
    q.add({"path": "C:/a/y.pdf"})
    assert [r["path"] for r in read_jsonl(f)] == ["C:/a/x.pdf", "C:/a/y.pdf"] and read_jsonl(f)[0]["guess"] == "unsure"
    assert "C:\\a\\Y.pdf" in q and q.remove("C:/a/x.pdf")["guess"] == "unsure" and q.remove("C:/nope.pdf") is None
    assert [r["path"] for r in read_jsonl(f)] == ["C:/a/y.pdf"] and len(PathList(f)) == 1


def test_path_list_repairs_duplicates_and_torn_lines(tmp_path):
    f = tmp_path / "q.jsonl"
    f.write_text('{"path": "C:/a.pdf", "n": 1}\n{"path": "C:/a.pdf", "n": 2}\nnot json\n', encoding="utf-8")
    q = PathList(f)
    assert len(q) == 1 and q.get("C:/a.pdf")["n"] == 2
    assert read_jsonl(f) == [{"path": "C:/a.pdf", "n": 2}]


# -- the run lock ---------------------------------------------------------------------------
def test_lock_refuses_a_second_holder_and_frees_on_release(tmp_path):
    f = tmp_path / "state" / "ingest.lock"
    with RunLock(f) as lock:
        assert json.loads(f.read_text(encoding="utf-8"))["pid"] == os.getpid() and not RunLock(f).busy()
        f.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")       # another live process holds it
        assert RunLock(f).busy()
        with pytest.raises(BSError) as err:
            RunLock(f).acquire()
        assert err.value.code == "BUSY"
        lock.release()
    assert not f.exists()


def test_lock_left_by_a_dead_process_is_taken_over(tmp_path):
    f = tmp_path / "ingest.lock"
    f.write_text(json.dumps({"pid": 2 ** 22 + 12345}), encoding="utf-8")
    assert not RunLock(f).busy()
    with RunLock(f):
        assert json.loads(f.read_text(encoding="utf-8"))["pid"] == os.getpid()
    assert not f.exists()


# -- rules ----------------------------------------------------------------------------------
def test_rules_round_trip_and_keep_unknown_keys(paths):
    paths.ensure()
    assert R.load_rules(paths) == R.empty_rules()
    rules = R.load_rules(paths)
    assert R.add_rule(rules, "skip_folders", "C:/Users/me/Slides") is True
    assert R.add_rule(rules, "skip_folders", "c:\\users\\me\\slides") is False       # the same folder
    rules["scanner_extra"] = {"kept": True}
    R.save_rules(paths, rules)
    back = R.load_rules(paths)
    assert back["skip_folders"] == ["C:/Users/me/Slides"] and back["scanner_extra"] == {"kept": True}
    assert set(R.KEYS) <= set(back) and R.remove_rule(back, "skip_folders", "C:/USERS/ME/SLIDES") is True
    assert back["skip_folders"] == []


def test_rules_that_are_not_json_are_reported_not_dropped(paths):
    paths.ensure()
    paths.rules.write_text("{not json", encoding="utf-8")
    with pytest.raises(BSError) as err:
        R.load_rules(paths)
    assert err.value.code == "BAD_RULES" and paths.rules.read_text(encoding="utf-8") == "{not json"


@pytest.mark.xfail(sys.platform != "win32", strict=False,
                   reason="rules match paths with Windows semantics; Linux and macOS matching is an open question")
def test_skip_rules():
    rules = {"skip_folders": ["C:/Users/me/Papers/Slides", "posters"],
             "skip_name_patterns": ["lecture-*-slides.pdf", "*/drafts-old/*.pdf"]}
    assert R.skips(rules, "C:/Users/me/Papers/slides/talk.pdf")
    assert R.skips(rules, "C:/Users/me/Papers/Slides/2024/talk.pdf")
    assert not R.skips(rules, "C:/Users/me/Papers/Slides-not/talk.pdf")
    assert R.skips(rules, "D:/work/Posters/a.pdf") and not R.skips(rules, "D:/work/posters.pdf")
    assert R.skips(rules, "D:/x/Lecture-12-Slides.pdf") and not R.skips(rules, "D:/x/lecture-notes.pdf")
    assert R.skips(rules, "D:/x/drafts-old/a.pdf") and not R.skips(rules, "D:/x/drafts/a.pdf")
    assert R.skips(R.empty_rules(), "D:/x/a.pdf") is None


@pytest.mark.xfail(sys.platform != "win32", strict=False,
                   reason="rules match paths with Windows semantics; Linux and macOS matching is an open question")
def test_treat_as_rules_know_how_they_matched():
    sha = "0123456789abcdef0123456789abcdef01234567"
    rules = {"treat_as_paper": [sha, "C:/p/thesis [final].pdf", "C:/p/reports", "tr-*.pdf", "notes.pdf"],
             "treat_as_not_paper": ["C:/p/handout.pdf"], "reconsider": ["C:/p/cover_letter_generation.pdf"]}
    assert R.says_paper(rules, "D:/anywhere/x.pdf", sha.upper()) == "file"
    assert R.says_paper(rules, "c:/P/Thesis [Final].pdf") == "file"
    assert R.says_paper(rules, "C:/p/reports/2020/a.pdf") == "folder"
    assert R.says_paper(rules, "D:/q/TR-0042.pdf") == "pattern" and R.says_paper(rules, "D:/q/notes.pdf") == "pattern"
    assert R.says_paper(rules, "D:/q/x.pdf", "f" * 40) is None and R.says_paper(rules, "C:/p/reports.pdf") is None
    assert R.says_not_paper(rules, "C:/p/handout.pdf") == "file" and R.says_not_paper(rules, "C:/p/other.pdf") is None
    assert R.wants_reconsider(rules, "c:\\p\\Cover_Letter_Generation.pdf") and not R.wants_reconsider(rules, "C:/p/x.pdf")


@pytest.mark.parametrize("name, glob", [
    ("lecture-03-slides.pdf", "lecture-*-slides.pdf"),
    ("Week12_Homework3.pdf", "Week*_Homework*.pdf"),
    ("notes.pdf", "notes.pdf"),
    ("2301.12345.pdf", "2301.12345.pdf"),            # would become *.*.pdf: kept as the exact name
    ("a1.pdf", "a1.pdf"),
    ("scan [2].pdf", "scan [[]*[]].pdf"),
])
def test_pattern_for(name, glob):
    assert R.pattern_for(name) == glob
    assert R.skips({"skip_name_patterns": [glob]}, f"C:/x/{name}")


def test_check_pattern():
    assert R.check_pattern(" lecture-*.pdf ") == "lecture-*.pdf"
    for broad in ("*", "*.pdf", "*.*", "a*.pdf", "[abc]*.pdf"):
        with pytest.raises(UsageError):
            R.check_pattern(broad)
