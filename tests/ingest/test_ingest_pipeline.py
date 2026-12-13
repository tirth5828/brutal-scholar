"""The ingest pipeline end to end: counts, entries, texts, privacy, resume, identity, rescan."""
import json
import os

import pytest

from brutal_scholar.config import Config
from brutal_scholar.fsutil import read_jsonl
from brutal_scholar.ingest import PARSER_DID_NOT_FINISH, SKIP_BY_NAME, SKIP_BY_TEXT, ingest
from brutal_scholar.model import Probe
from helpers.pdfgen import PAPERS, make_paper


def run(paths, root, **kw):
    kw.setdefault("sync_index", False)
    return ingest(paths, [root], config=kw.pop("config", Config()), **kw)


def by_title(entries, start):
    return next(e for e in entries if e.title.startswith(start))


# -- the whole tree ---------------------------------------------------------------------
def test_tree_end_to_end(cli, tree, paths, probes, library, grep_data, untouched, secret, fwd):
    check_sources = untouched()
    code, out = cli("ingest", tree, "--offline")
    assert code == 0, out
    d = out["data"]
    assert (d["pdf"], d["new"], d["personal"], d["not_paper"], d["unsure"], d["unreadable"]) == (7, 3, 2, 1, 1, 0)
    assert d["attached"] == 0 and d["known"] == 0 and d["opened"] == 6
    assert d["resumed"] is False and d["complete"] is True and d["seconds"] >= 0
    assert d["index"]["added"] == 3
    assert d["quarantine"] == 1 and d["skip_list"] == 2

    entries = library()
    assert sorted(e.title for e in entries) == sorted(p["title"] for p in PAPERS.values())
    for e in entries:
        assert e.kind == "reference" and e.kind_confirmed is True
        assert e.abstract and e.provenance["abstract"] == "pypdf"
        assert e.provenance["title"] == e.title_source and e.provenance["kind"] == "default"
        (f,) = e.files
        assert f.missing is False and f.pages and os.path.isfile(f.path)
        text = paths.entry_dir(e.slug) / "text" / f"{f.sha1[:12]}.pypdf.md"
        assert text.is_file() and "<!-- page 1 -->" in text.read_text(encoding="utf-8")

    # The file skipped by name was never opened; the one skipped by its text was opened once, by the probe.
    assert "resume_final.pdf" not in probes.names()
    assert probes.names().count("private-memo.pdf") == 1

    # The skip list holds a path, a reason and a time, and nothing else.
    skip = read_jsonl(paths.skip_list)
    assert {os.path.basename(s["path"]): s["reason"] for s in skip} == {
        "resume_final.pdf": SKIP_BY_NAME, "private-memo.pdf": SKIP_BY_TEXT}
    assert all(set(s) == {"path", "reason", "at"} for s in skip)

    # No text of the personal file is anywhere under the data folder, and the journal forgot it.
    assert grep_data(secret) == []
    assert "private-memo" not in paths.scan_journal.read_text(encoding="utf-8")

    (q,) = read_jsonl(paths.quarantine)
    assert q["path"] == fwd(tree / "sub" / "unsure-report.pdf")
    assert q["guess"] == "not-paper" and q["reasons"] == ["no references section found"]
    check_sources()


def test_second_run_opens_no_pdf(tree, paths, probes, library):
    first = run(paths, tree)
    assert first["opened"] == 6
    probes.calls.clear()
    again = run(paths, tree)
    assert probes.calls == []                               # nothing was opened
    assert (again["new"], again["known"], again["attached"]) == (0, 3, 0)
    assert (again["personal"], again["not_paper"], again["unsure"]) == (2, 1, 1)
    assert again["opened"] == 0 and again["unchanged"] == 5 and again["resumed"] is False
    assert len(library()) == 3
    assert len(read_jsonl(paths.quarantine)) == 1            # listed once, not once per run
    assert len(read_jsonl(paths.skip_list)) == 2


def test_progress_is_called_with_counts(root, paths, probes):
    for i in range(26):
        make_paper(root / f"paper-{i:02d}.pdf", title=f"A Study Of Topic Number {i} In Depth",
                   abstract=f"Topic {i} is studied here in detail with experiments. " * 6,
                   intro="We introduce the topic and the method. " * 6, body_pages=1)
    said = []
    report = run(paths, root, progress=said.append)
    assert report["new"] == 26
    assert any("25 read" in m and "25 new" in m for m in said)


# -- kill and resume --------------------------------------------------------------------
def test_run_stopped_midway_resumes_with_no_duplicates(tree, paths, probes, library):
    probes.raise_at[3] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(paths, tree)
    stopped_on = probes.calls[2]
    done_before = len(library())
    probes.calls.clear()

    report = run(paths, tree)
    assert report["resumed"] is True and report["complete"] is True
    assert report["did_not_finish"] == 0                     # a run stopped by hand does not blame the file
    assert stopped_on in probes.calls                        # it was read again
    assert report["new"] + report["known"] == 3 and report["new"] == 3 - done_before
    entries = library()
    assert sorted(e.title for e in entries) == sorted(p["title"] for p in PAPERS.values())
    assert len({f.sha1 for e in entries for f in e.files}) == 3
    assert [q["reasons"] for q in read_jsonl(paths.quarantine)] == [["no references section found"]]

    probes.calls.clear()
    third = run(paths, tree)
    assert probes.calls == [] and third["resumed"] is False and third["known"] == 3


def test_run_killed_after_the_parser_came_back_loses_nothing(tree, paths, probes, library, monkeypatch, killed):
    """Killed between the probe and the stored outcome: the file is read again and lands in the same entry."""
    from brutal_scholar.store import Store
    real_create = Store.create
    state = {"n": 0}

    def create_then_die(self, entry):
        out = real_create(self, entry)
        state["n"] += 1
        if state["n"] == 2:
            raise killed()                                   # the entry is on disk, its text and journal line are not
        return out
    monkeypatch.setattr(Store, "create", create_then_die)
    with pytest.raises(killed):
        run(paths, tree)
    monkeypatch.setattr(Store, "create", real_create)
    assert len(library()) == 2

    report = run(paths, tree)
    assert report["resumed"] is True and report["did_not_finish"] == 0
    assert (report["new"], report["known"]) == (1, 2)
    entries = library()
    assert len(entries) == 3
    for e in entries:                                        # the half-stored entry got its text
        assert (paths.entry_dir(e.slug) / "text" / f"{e.files[0].sha1[:12]}.pypdf.md").is_file()


def test_file_with_start_and_no_done_is_quarantined_not_reopened(tree, paths, probes, library, killed):
    probes.raise_at[2] = killed()
    with pytest.raises(killed):
        run(paths, tree)
    crashed_on = probes.calls[1]
    probes.calls.clear()

    report = run(paths, tree)
    assert crashed_on not in probes.calls                    # never opened again automatically
    assert report["did_not_finish"] == 1 and report["resumed"] is True
    crashed = [q for q in read_jsonl(paths.quarantine) if q["path"] == crashed_on]
    assert len(crashed) == 1 and crashed[0]["reasons"] == [PARSER_DID_NOT_FINISH]

    probes.calls.clear()
    third = run(paths, tree)
    assert probes.calls == [] and third["did_not_finish"] == 0
    assert len([q for q in read_jsonl(paths.quarantine) if q["path"] == crashed_on]) == 1
    assert all(f.path != crashed_on for e in library() for f in e.files)


def test_second_stop_in_a_row_on_the_same_file_is_treated_as_a_hang(root, paths, probes):
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    for _ in range(2):
        probes.raise_at[len(probes.calls) + 1] = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            run(paths, root)
    probes.calls.clear()
    report = run(paths, root)
    assert probes.calls == [] and report["did_not_finish"] == 1
    assert read_jsonl(paths.quarantine)[0]["reasons"] == [PARSER_DID_NOT_FINISH]


def test_changed_file_is_read_again_even_after_a_crash(root, paths, probes, killed, library):
    target = make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    probes.raise_at[1] = killed()
    with pytest.raises(killed):
        run(paths, root)
    make_paper(target, **{**PAPERS["zebra"], "intro": PAPERS["zebra"]["intro"] + " A new closing sentence."})
    report = run(paths, root)
    assert report["new"] == 1 and report["did_not_finish"] == 0 and len(library()) == 1


def test_parser_error_on_one_file_does_not_stop_the_run(tree, paths, probes, library):
    probes.raise_for["quantum.pdf"] = ValueError("broken xref")
    report = run(paths, tree)
    assert report["unreadable"] == 1 and report["new"] == 2 and report["complete"] is True
    probes.calls.clear()
    again = run(paths, tree)
    assert probes.calls == [] and again["unreadable"] == 1   # not retried while the file is unchanged


def test_locked_file_is_tried_again_next_run(tree, paths, probes, library, fwd):
    def locked(probe):
        return Probe(path=probe.path, sha1="", size=0, mtime_ns=0, n_pages=0, verdict="unreadable",
                     reasons=["cannot read file: PermissionError"])
    probes.override["quantum.pdf"] = locked
    report = run(paths, tree)
    assert report["unreadable"] == 1 and report["new"] == 2
    del probes.override["quantum.pdf"]
    probes.calls.clear()
    again = run(paths, tree)
    assert probes.calls == [fwd(tree / "quantum.pdf")]
    assert again["new"] == 1 and len(library()) == 3


def test_limit_bounds_a_run_and_the_next_run_continues(cli, tree, paths, probes, library):
    code, out = cli("ingest", tree, "--offline", "--no-index", "--limit", "2")
    assert code == 0 and out["data"]["opened"] == 2 and out["data"]["complete"] is False
    assert any("--limit" in w for w in out["warnings"])
    code, out = cli("ingest", tree, "--offline", "--no-index")
    assert out["data"]["resumed"] is True and out["data"]["complete"] is True and out["data"]["opened"] == 4
    assert len(library()) == 3 and len(probes.calls) == 6


def test_two_ingests_cannot_run_at_once(tree, paths, probes):
    from brutal_scholar.errors import BSError
    from brutal_scholar.ingest import lock_file
    from brutal_scholar.journal import RunLock
    paths.ensure()
    lock = RunLock(lock_file(paths)).acquire()
    lock.file.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")     # held by another live process
    with pytest.raises(BSError) as err:
        run(paths, tree)
    assert err.value.code == "BUSY" and probes.calls == []
    lock.file.write_text(json.dumps({"pid": 2 ** 22 + 12345}), encoding="utf-8")  # its owner died: taken over
    assert run(paths, tree)["new"] == 3
    assert not lock.file.exists()


# -- one entry per work -----------------------------------------------------------------
def test_copy_under_another_name_attaches_to_the_same_entry(root, paths, probes, library, copy_file, fwd):
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    assert run(paths, root)["new"] == 1
    copy_file(root / "zebra.pdf", root / "elsewhere" / "a copy of zebra (1).pdf")
    report = run(paths, root)
    assert (report["new"], report["attached"], report["known"]) == (0, 1, 1)
    (entry,) = library()
    assert sorted(f.path for f in entry.files) == sorted(
        [fwd(root / "zebra.pdf"), fwd(root / "elsewhere" / "a copy of zebra (1).pdf")])
    assert len({f.sha1 for f in entry.files}) == 1 and not any(f.missing for f in entry.files)


def test_changed_file_at_the_same_path_keeps_one_entry_with_two_file_refs(root, paths, probes, library):
    target = make_paper(root / "my draft.pdf", **PAPERS["quantum"])
    run(paths, root)
    (before,) = library()
    old_sha1 = before.files[0].sha1
    make_paper(target, **{**PAPERS["quantum"], "intro": PAPERS["quantum"]["intro"] + " One more paragraph of text."})
    report = run(paths, root)
    assert (report["new"], report["attached"], report["superseded"]) == (0, 1, 1)
    (entry,) = library()
    assert entry.id == before.id and len(entry.files) == 2
    old, new = entry.files
    assert old.sha1 == old_sha1 and old.missing is True
    assert new.sha1 != old_sha1 and new.missing is False and new.path == old.path
    texts = sorted(p.name for p in (paths.entry_dir(entry.slug) / "text").iterdir())
    assert texts == sorted([f"{old.sha1[:12]}.pypdf.md", f"{new.sha1[:12]}.pypdf.md"])


def test_path_reused_for_a_different_work_makes_a_second_entry(root, paths, probes, library):
    target = make_paper(root / "download.pdf", arxiv_stamp="2501.00001", **PAPERS["zebra"])
    run(paths, root)
    make_paper(target, arxiv_stamp="2502.00002", **PAPERS["sourdough"])
    report = run(paths, root)
    assert report["new"] == 1 and report["attached"] == 0
    entries = library()
    assert len(entries) == 2
    zebra, sourdough = by_title(entries, "Tracking Zebra"), by_title(entries, "Fermentation")
    assert zebra.ids.arxiv == "2501.00001" and zebra.files[0].missing is True
    assert sourdough.ids.arxiv == "2502.00002" and sourdough.files[0].missing is False
    assert sourdough.provenance["ids.arxiv"] == "pdf-page-1"


def test_library_remembers_files_when_the_journal_is_lost(tree, paths, probes, library):
    run(paths, tree)
    os.remove(paths.scan_journal)
    probes.calls.clear()
    report = run(paths, tree)
    assert report["known"] == 3 and report["new"] == 0 and len(library()) == 3
    assert not any(os.path.basename(p) in ("zebra.pdf", "quantum.pdf", "sourdough.pdf") for p in probes.calls)


def test_entry_removed_by_hand_is_built_again(tree, paths, probes, library):
    import shutil
    run(paths, tree)
    shutil.rmtree(paths.entry_dir(by_title(library(), "Tracking Zebra").slug))
    report = run(paths, tree)
    assert report["new"] == 1 and len(library()) == 3


def test_flags_and_ids_from_the_file_name_are_recorded(root, paths, probes, library):
    make_paper(root / "2501.01234v2.pdf", **PAPERS["zebra"])

    def flagged(probe):
        probe.flags = ["tiny-text", "line-numbers"]
        return probe
    probes.override["2501.01234v2.pdf"] = flagged
    run(paths, root)
    (entry,) = library()
    assert entry.ids.arxiv == "2501.01234" and entry.provenance["ids.arxiv"] == "file-name"
    assert entry.provenance["flags"] == "line-numbers,tiny-text"
    assert entry.files[0].arxiv_version == "v2"


@pytest.mark.parametrize("meta_title, title, source", [
    ("A template for the arxiv style", "rag-end2end", "file-name"),          # the LaTeX template's own title
    ("Fine-tune the Entire RAG Architecture", "Fine-tune the Entire RAG Architecture", "pdf-metadata"),
])
def test_a_template_metadata_title_never_names_an_entry(root, paths, probes, library, meta_title, title, source):
    make_paper(root / "rag-end2end.pdf", **PAPERS["zebra"])

    def no_title_on_page_1(probe):
        probe.title, probe.meta_title = "", meta_title
        return probe
    probes.override["rag-end2end.pdf"] = no_title_on_page_1
    run(paths, root)
    (entry,) = library()
    assert (entry.title, entry.title_source) == (title, source)
    assert "template" not in entry.slug


def test_a_record_the_caller_knows_names_the_folder(root, paths, probes, library, fwd):
    """`prefill` fills a new entry in before it is stored, so the folder name is made from it."""
    from brutal_scholar.model import Author
    make_paper(root / "zebra.pdf", **PAPERS["zebra"])
    seen = []

    def prefill(entry, path):
        seen.append((path, entry.title, entry.slug))
        entry.title, entry.year, entry.authors = "Known Title of the Zebra Paper", 2021, [Author(name="Ada Example")]
        entry.provenance["title"] = "caller"
    report = run(paths, root, prefill=prefill)
    (entry,) = library()
    assert report["new"] == 1
    assert entry.slug == "2021-example-known-title-of-the-zebra"
    assert (entry.title, entry.provenance["title"]) == ("Known Title of the Zebra Paper", "caller")
    assert seen == [(fwd(root / "zebra.pdf"), PAPERS["zebra"]["title"], "")]     # the page-1 title, no folder yet
    assert [p.name for p in paths.library.iterdir()] == [entry.slug]

    seen.clear()
    assert run(paths, root, prefill=prefill)["unchanged"] == 1 and seen == []     # only a new entry is filled in


def test_a_pdf_for_a_lead_makes_it_a_reference(cli, root, paths, probes, library):
    code, out = cli("add", "arXiv:2501.01234", "--as", "lead", "--offline", "--no-index")
    assert code == 0 and out["data"]["entry"]["kind"] == "lead"
    make_paper(root / "zebra.pdf", arxiv_stamp="2501.01234", **PAPERS["zebra"])
    report = run(paths, root)
    assert (report["new"], report["attached"]) == (0, 1)
    (entry,) = library()
    assert entry.kind == "reference" and entry.title.startswith("Tracking Zebra") and entry.abstract
    assert len(entry.files) == 1


# -- rescan and status ------------------------------------------------------------------
def test_rescan_marks_a_deleted_file_missing_and_keeps_the_entry(cli, tree, paths, probes, library):
    cli("ingest", tree, "--offline", "--no-index")
    os.remove(tree / "zebra.pdf")
    probes.calls.clear()
    code, out = cli("ingest", tree, "--rescan", "--offline", "--no-index")
    assert code == 0, out
    d = out["data"]
    assert (d["files_checked"], d["files_missing"], d["files_changed"], d["files_restored"]) == (3, 1, 0, 0)
    assert probes.calls == []
    entries = library()
    assert len(entries) == 3                                  # never deleted
    zebra = by_title(entries, "Tracking Zebra")
    assert zebra.files[0].missing is True
    assert all(not f.missing for e in entries if e.id != zebra.id for f in e.files)


def test_rescan_with_no_folders_picks_up_changed_files(cli, tree, paths, probes, library):
    cli("ingest", tree, "--offline", "--no-index")
    make_paper(tree / "quantum.pdf", **{**PAPERS["quantum"], "intro": PAPERS["quantum"]["intro"] + " Revised text."})
    probes.calls.clear()
    code, out = cli("ingest", "--rescan", "--offline", "--no-index")
    assert code == 0, out
    assert out["data"]["files_changed"] == 1 and out["data"]["attached"] == 1
    assert probes.names() == ["quantum.pdf"]
    quantum = by_title(library(), "Error Mitigation")
    assert [f.missing for f in quantum.files] == [True, False]


def test_status_counts_without_scanning(cli, tree, paths, probes):
    code, out = cli("ingest", "--status")
    assert code == 0 and out["data"]["journal"]["files"] == 0 and out["data"]["journal"]["last_run"]["state"] == "never"
    cli("ingest", tree, "--offline", "--no-index")
    probes.calls.clear()
    code, out = cli("ingest", "--status")
    d = out["data"]
    assert probes.calls == []
    assert d["journal"]["by_verdict"] == {"not-paper": 1, "paper": 3, "unsure": 1}
    assert d["journal"]["last_run"] == {"state": "finished", "complete": True, "at": d["journal"]["last_run"]["at"]}
    assert (d["quarantine"], d["skip_list"], d["running"]) == (1, 2, False)


def test_no_folders_is_a_usage_error(cli):
    code, out = cli("ingest", "--offline")
    assert code == 2 and out["error"]["code"] == "USAGE"
