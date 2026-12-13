"""watcher run and watcher status: one pass over the paper folders and the drop folder."""
import json
import os
import time

import pytest
from helpers.pdfgen import PAPERS, make_paper
from watchkit import snapshot

from brutal_scholar import ideas


def _pdfs(folder, *names):
    return [make_paper(folder / f"{n}.pdf", **PAPERS[n]) for n in names]


# --------------------------------------------------------------------------- nothing to watch


def test_watcher_on_an_empty_data_folder(cli, paths):
    code, out = cli("watcher", "run")
    assert code == 0, out
    data = out["data"]
    assert data["outcome"] == "nothing-to-watch" and data["folders"] == [] and data["drop_folder"] is None
    assert data["ingest"]["status"] == "skipped" and data["seeds"]["moved"] == []
    code, out = cli("watcher", "status")
    assert code == 0 and out["data"]["last_pass"]["outcome"] == "nothing-to-watch"


def test_status_before_any_pass(cli):
    code, out = cli("watcher", "status")
    assert code == 0 and out["data"]["last_pass"] is None and out["data"]["passes"] == 0


def test_a_configured_folder_that_is_gone_is_a_warning_not_a_traceback(cli, config, tmp_path):
    config(paper_folders=[str(tmp_path / "unplugged-drive" / "papers")])
    code, out = cli("watcher", "run")
    assert code == 0 and out["data"]["folders"][0]["present"] is False
    assert out["data"]["ingest"]["status"] == "skipped"
    assert any("not there" in w for w in out["warnings"])


def test_a_broken_state_file_is_started_again(cli, paths):
    paths.state.mkdir(parents=True)
    paths.watcher_state.write_text("{not json", encoding="utf-8")
    assert cli("watcher", "status")[0] == 0
    code, out = cli("watcher", "run")
    assert code == 0 and json.loads(paths.watcher_state.read_text(encoding="utf-8"))["passes"] == 1


# --------------------------------------------------------------------------- the paper folders


def test_a_pass_ingests_new_pdfs_and_the_next_pass_only_changed_ones(cli, config, papers, library, paths):
    config(paper_folders=[str(papers)])
    _pdfs(papers, "zebra", "quantum")
    code, out = cli("watcher", "run", "--once")
    assert code == 0, out
    first = out["data"]
    assert first["outcome"] == "ok" and first["ingest"]["status"] == "done" and first["ingest"]["new"] == 2
    assert len(library()) == 2
    code, out = cli("watcher", "run")
    assert out["data"]["ingest"]["new"] == 0 and out["data"]["ingest"]["opened"] == 0
    assert out["data"]["ingest"]["unchanged"] == 2
    _pdfs(papers, "sourdough")
    time.sleep(0.01)
    code, out = cli("watcher", "run")
    assert out["data"]["ingest"]["new"] == 1 and out["data"]["ingest"]["opened"] == 1 and len(library()) == 3
    state = json.loads(paths.watcher_state.read_text(encoding="utf-8"))
    assert state["passes"] == 3 and state["last_pass"]["ingest"]["new"] == 1


def test_another_ingest_holding_the_lock_makes_a_busy_pass_that_exits_0(cli, config, papers, paths, drop, library):
    from brutal_scholar.journal import RunLock
    config(paper_folders=[str(papers)], drop_folder=str(drop))
    _pdfs(papers, "zebra")
    (drop / "seed.md").write_text("an idea from the phone", encoding="utf-8")
    paths.ensure()
    lock = RunLock(paths.ingest_lock).acquire()
    lock.file.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")     # held by another live process
    try:
        code, out = cli("watcher", "run")
    finally:
        lock.file.unlink()
    assert code == 0 and out["data"]["outcome"] == "busy" and out["data"]["ingest"]["status"] == "busy"
    assert library() == []
    assert len(out["data"]["seeds"]["moved"]) == 1           # seeds do not wait for the ingest
    code, out = cli("watcher", "status")
    assert out["data"]["last_pass"]["outcome"] == "busy"


def test_two_passes_never_overlap(cli, config, papers, paths):
    config(paper_folders=[str(papers)])
    paths.state.mkdir(parents=True)
    lock_file = paths.state / "watcher.lock"
    lock_file.write_text(json.dumps({"pid": os.getppid()}), encoding="utf-8")
    try:
        code, out = cli("watcher", "run")
    finally:
        lock_file.unlink()
    assert code == 0 and out["data"]["outcome"] == "busy" and "watcher pass" in out["data"]["reason"]
    assert not paths.watcher_state.exists()


def test_an_ingest_that_fails_is_recorded_and_its_fix_shown(cli, config, papers, paths):
    config(paper_folders=[str(papers)])
    _pdfs(papers, "zebra")
    paths.state.mkdir(parents=True)
    paths.rules.write_text("{broken", encoding="utf-8")
    code, out = cli("watcher", "run")
    assert code == 1 and out["error"]["code"] == "BAD_RULES" and out["error"]["fix"]
    code, out = cli("watcher", "status")
    assert out["data"]["last_pass"]["outcome"] == "error"
    assert out["data"]["last_pass"]["ingest"]["code"] == "BAD_RULES"
    assert not (paths.state / "watcher.lock").exists()


# --------------------------------------------------------------------------- the drop folder


def test_new_seeds_move_from_the_drop_folder_into_the_inbox(cli, config, drop, paths):
    config(drop_folder=str(drop), capture_channel="shortcut")
    plain = "Collars that harvest power from the zebra's stride\r\nsecond line \u00e9\n".encode("utf-8")
    (drop / "plain.txt").write_bytes(plain)
    (drop / "front.md").write_text("---\ncaptured: 2026-12-01T08:30:00+00:00\nvia: remote\n---\nRemote idea\n",
                                   encoding="utf-8", newline="\n")
    (drop / "empty.md").write_text("   \n", encoding="utf-8")
    (drop / ".partial.md").write_text("still syncing", encoding="utf-8")
    code, out = cli("watcher", "run")
    assert code == 0, out
    seeds = out["data"]["seeds"]
    assert sorted(seeds["moved"]) == ["front.md", "plain.txt"]
    assert seeds["left"] == [{"file": "empty.md", "reason": "it is empty"}]
    assert sorted(p.name for p in drop.iterdir()) == [".partial.md", "empty.md"]
    waiting = ideas.pending(paths, ideas_cfg(paths))
    assert sorted((w.source, w.path.name) for w in waiting if w.source == "drop") == [("drop", "empty.md")]
    waiting = [w for w in waiting if w.source == "inbox"]
    assert len(waiting) == 2 and all(w.path.parent == paths.inbox for w in waiting)
    by_text = {w.seed: w for w in waiting}
    assert by_text[plain].via == "shortcut"                  # the seed's bytes, exactly as captured
    remote = by_text[b"Remote idea\n"]
    assert remote.via == "remote" and ideas.iso(remote.captured) == "2026-12-01T08:30:00+00:00"
    code, out = cli("watcher", "run")
    assert out["data"]["seeds"]["moved"] == []
    assert sum(w.source == "inbox" for w in ideas.pending(paths, ideas_cfg(paths))) == 2


def ideas_cfg(paths):
    from brutal_scholar.config import load_config
    return load_config(paths)


def test_a_drop_folder_that_is_not_there_is_a_warning(cli, config, tmp_path):
    config(drop_folder=str(tmp_path / "icloud-not-synced"))
    code, out = cli("watcher", "run")
    assert code == 0 and out["data"]["drop_folder"]["present"] is False
    assert any("drop folder" in w for w in out["warnings"])


@pytest.mark.parametrize("network", ["//nas/share/drop", "\\\\nas\\share\\drop"])
def test_a_network_drop_folder_is_never_opened(cli, config, monkeypatch, network):
    from brutal_scholar import ideas as ideas_mod
    monkeypatch.setattr(ideas_mod, "pending", lambda *a, **k: pytest.fail("the network folder was read"))
    config(drop_folder=network)
    code, out = cli("watcher", "run")
    assert code == 0 and out["data"]["drop_folder"]["network"] is True
    assert any("network" in w for w in out["warnings"])


def test_a_seed_that_is_not_utf8_stays_where_it_is(cli, config, drop):
    config(drop_folder=str(drop))
    (drop / "odd.txt").write_bytes(b"\xff\xfe\x00broken")
    code, out = cli("watcher", "run")
    assert code == 0 and out["data"]["seeds"]["left"][0]["file"] == "odd.txt"
    assert (drop / "odd.txt").exists()


# --------------------------------------------------------------------------- dry run and status


def test_a_dry_run_changes_nothing(cli, config, papers, drop, data_dir, library):
    config(paper_folders=[str(papers)], drop_folder=str(drop))
    _pdfs(papers, "zebra", "quantum")
    (drop / "idea.md").write_text("an idea", encoding="utf-8")
    before = snapshot(data_dir, papers, drop)
    code, out = cli("watcher", "run", "--dry-run")
    assert code == 0, out
    data = out["data"]
    assert data["dry_run"] is True and data["ingest"]["status"] == "dry-run"
    assert len(data["ingest"]["new"]) == 2 and data["seeds"]["would_move"] == ["idea.md"]
    assert snapshot(data_dir, papers, drop) == before
    assert library() == []


def test_a_dry_run_after_a_pass_sees_only_the_changed_file(cli, config, papers):
    config(paper_folders=[str(papers)])
    zebra, _ = _pdfs(papers, "zebra", "quantum")
    assert cli("watcher", "run")[0] == 0
    make_paper(zebra, **{**PAPERS["zebra"], "title": "Tracking Zebra Migration with Cheaper Collars"})
    os.utime(zebra, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
    code, out = cli("watcher", "run", "--dry-run")
    ing = out["data"]["ingest"]
    assert ing["new"] == [] and [p.rsplit("/", 1)[-1] for p in ing["changed"]] == ["zebra.pdf"]
    assert ing["unchanged"] == 1


def test_status_shows_the_folders_and_what_the_last_pass_found(cli, config, papers, drop, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "C:/tools/brutal-scholar.exe")
    config(paper_folders=[str(papers)], drop_folder=str(drop))
    _pdfs(papers, "zebra")
    cli("watcher", "run")
    code, out = cli("watcher", "status")
    assert code == 0
    data = out["data"]
    assert data["folders"] == [{"path": str(papers).replace("\\", "/"), "present": True}]
    assert data["drop_folder"]["present"] is True and data["passes"] == 1
    last = data["last_pass"]
    assert last["outcome"] == "ok" and last["ingest"]["new"] == 1 and last["finished"]
    assert data["command"] == "C:/tools/brutal-scholar.exe"


def test_a_seed_of_only_unicode_spaces_or_a_failed_capture_never_stops_the_pass(cli, config, drop, monkeypatch):
    from brutal_scholar import ideas as ideas_mod
    from brutal_scholar.errors import BSError
    config(drop_folder=str(drop))
    (drop / "nbsp.md").write_bytes("\u00a0\u2003\n".encode("utf-8"))
    (drop / "real.md").write_text("a real idea", encoding="utf-8")
    code, out = cli("watcher", "run")
    assert code == 0 and out["data"]["seeds"]["moved"] == ["real.md"]
    assert out["data"]["seeds"]["left"] == [{"file": "nbsp.md", "reason": "it is empty"}]

    def busy(*a, **k):
        raise BSError("No free name for the inbox file.", "Try the capture again.", code="INBOX_BUSY")
    monkeypatch.setattr(ideas_mod, "capture", busy)
    (drop / "later.md").write_text("another idea", encoding="utf-8")
    code, out = cli("watcher", "run")
    assert code == 0 and (drop / "later.md").exists()
    assert {"file": "later.md", "reason": "it could not be moved: No free name for the inbox file."} \
        in out["data"]["seeds"]["left"]
