"""`idea capture | inbox | intake`: the seed is kept byte for byte, and no file is ever deleted."""
import os
import re

import pytest

from brutal_scholar.records import read_record

AWKWARD = "  Contrastive\tlearning for ZEBRA collars --- maybe?\r\nSecond line with trailing spaces   \nüber-cheap LoRA—really\n\n"


def _inbox_files(paths):
    return sorted(p for p in paths.inbox.iterdir() if p.is_file())


def test_capture_writes_one_inbox_file_with_its_time_and_channel(cli, paths):
    code, out = cli("idea", "capture", "LoRA adapters for tiny speech models", "--via", "shortcut")
    assert code == 0 and out["ok"]
    files = _inbox_files(paths)
    assert len(files) == 1 and re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}\.md", files[0].name)
    assert out["data"]["file"] == files[0].name and out["data"]["via"] == "shortcut"
    meta, body = read_record(files[0])
    assert set(meta) == {"captured", "via"} and meta["via"] == "shortcut"
    assert body.strip() == "LoRA adapters for tiny speech models"


@pytest.mark.parametrize("through", ["argument", "stdin"])
def test_the_seed_survives_byte_for_byte_from_capture_to_seed_md(cli, paths, stdin, through):
    if through == "stdin":
        stdin(AWKWARD.encode("utf-8"))
        code, out = cli("idea", "capture", "-")
    else:
        code, out = cli("idea", "capture", AWKWARD)
    assert code == 0, out
    code, taken = cli("idea", "intake", out["data"]["file"])
    assert code == 0, taken
    seed = paths.ideas / taken["data"]["id"] / "seed.md"
    assert seed.read_bytes() == AWKWARD.encode("utf-8")


def test_capture_refuses_an_empty_seed(cli, paths, stdin):
    stdin("   \n\t\n")
    code, out = cli("idea", "capture", "-")
    assert code == 2 and out["error"]["code"] == "USAGE"
    code, out = cli("idea", "capture")
    assert code == 2
    assert not paths.inbox.exists() or not _inbox_files(paths)


def test_two_seeds_captured_in_the_same_second_keep_their_order(cli):
    for n in range(5):
        cli("idea", "capture", f"seed number {n}")
    code, out = cli("idea", "inbox")
    assert code == 0
    assert [p["gist"] for p in out["data"]["pending"]] == [f"seed number {n}" for n in range(5)]


def test_inbox_lists_the_inbox_and_the_drop_folder_in_capture_order(cli, paths, config, tmp_path):
    drop = tmp_path / "iCloud Drive" / "Ideas"
    drop.mkdir(parents=True)
    config(drop_folder=str(drop))
    old = drop / "walk-idea.txt"
    old.write_bytes(b"dictated on a walk")
    os.utime(old, (1_700_000_000, 1_700_000_000))             # 2023: before anything captured now
    (drop / "later.md").write_bytes(b"a later dictation")
    os.utime(drop / "later.md", (4_000_000_000, 4_000_000_000))  # 2096: after everything
    (drop / "scan.pdf").write_bytes(b"%PDF-1.4")
    (drop / ".hidden.md").write_bytes(b"sync junk")
    (drop / "ignored.txt.icloud").write_bytes(b"placeholder")
    cli("idea", "capture", "typed in chat")
    code, out = cli("idea", "inbox")
    assert code == 0 and out["warnings"] == []
    pending = out["data"]["pending"]
    assert [p["file"] for p in pending][0] == "walk-idea.txt" and pending[-1]["file"] == "later.md"
    assert len(pending) == 3
    by_file = {p["file"]: p for p in pending}
    assert by_file["walk-idea.txt"]["source"] == "drop" and by_file["walk-idea.txt"]["via"] == "shortcut"
    assert [p for p in pending if p["source"] == "inbox"][0]["via"] == "chat"
    assert out["data"]["drop_folder"].endswith("iCloud Drive/Ideas")


def test_inbox_warns_when_the_drop_folder_is_missing(cli, config, tmp_path):
    config(drop_folder=str(tmp_path / "not-synced-yet"))
    code, out = cli("idea", "inbox")
    assert code == 0 and out["data"]["pending"] == []
    assert any("drop folder" in w for w in out["warnings"])


def test_intake_moves_the_inbox_file_to_done_unchanged(cli, paths):
    cli("idea", "capture", "keep me")
    original = _inbox_files(paths)[0]
    before = original.read_bytes()
    code, out = cli("idea", "intake", original.name)
    assert code == 0
    assert not original.exists()
    kept = paths.inbox_done / original.name
    assert kept.read_bytes() == before
    assert out["data"]["moved_to"].endswith("inbox/done/" + original.name)
    meta, body = read_record(paths.ideas / out["data"]["id"] / "idea.md")
    assert meta["state"] == "seed" and meta["captured_via"] == "chat" and meta["stages"] == {}
    assert set(meta) >= {"id", "state", "mode", "created", "updated", "captured_via", "projects", "revisit",
                         "drop_reason", "stages"}
    assert original.name in body


def test_intake_of_a_drop_file_without_front_matter_keeps_every_byte(cli, paths, config, tmp_path):
    drop = tmp_path / "drop"
    drop.mkdir()
    config(drop_folder=str(drop))
    raw = "﻿What if  diffusion models\r\nplanned robot paths?".encode("utf-8")
    seed_file = drop / "Idea 2026-12-13 08.15.txt"
    seed_file.write_bytes(raw)
    code, out = cli("idea", "intake", str(seed_file))
    assert code == 0, out
    assert (paths.ideas / out["data"]["id"] / "seed.md").read_bytes() == raw
    assert out["data"]["captured_via"] == "shortcut"
    assert not seed_file.exists() and (paths.inbox_done / seed_file.name).read_bytes() == raw


def test_intake_refuses_a_file_outside_the_inbox_and_leaves_it_alone(cli, tmp_path):
    stray = tmp_path / "elsewhere.md"
    stray.write_text("not an inbox seed", encoding="utf-8")
    code, out = cli("idea", "intake", str(stray))
    assert code == 2 and out["error"]["code"] == "USAGE" and out["error"]["fix"]
    assert stray.read_text(encoding="utf-8") == "not an inbox seed"
    code, out = cli("idea", "intake", "no-such-seed.md")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"


def test_intake_twice_says_the_seed_was_taken_in_already(cli, paths):
    cli("idea", "capture", "only once")
    name = _inbox_files(paths)[0].name
    assert cli("idea", "intake", name)[0] == 0
    code, out = cli("idea", "intake", name)
    assert code == 2 and "taken in already" in out["error"]["message"]


def test_intake_needs_a_file_or_text_but_not_both(cli, stdin):
    assert cli("idea", "intake")[0] == 2
    stdin("text")
    assert cli("idea", "intake", "x.md", "--text", "-")[0] == 2


def test_intake_refuses_an_empty_file_and_leaves_it_in_place(cli, paths, config, tmp_path):
    drop = tmp_path / "drop"
    drop.mkdir()
    config(drop_folder=str(drop))
    (drop / "empty.txt").write_bytes(b"  \n")
    code, out = cli("idea", "intake", "empty.txt")
    assert code == 2 and (drop / "empty.txt").exists()
    assert not paths.ideas.exists() or not any(paths.ideas.iterdir())


def test_ids_count_up_and_text_intake_takes_a_mode(cli, stdin):
    stdin("first")
    a = cli("idea", "intake", "--text", "-")[1]["data"]
    b = cli("idea", "intake", "--text", "second idea", "--mode", "quick")[1]["data"]
    assert (a["id"], a["mode"]) == ("idea-0001", "full")
    assert (b["id"], b["mode"]) == ("idea-0002", "quick")
    assert a["next"] == "intake" and a["skill"] == "brutal-scholar:idea-intake"


def test_a_name_already_in_done_is_kept_beside_the_new_one(cli, paths):
    cli("idea", "capture", "new seed")
    name = _inbox_files(paths)[0].name
    paths.inbox_done.mkdir(parents=True)
    (paths.inbox_done / name).write_text("an older file with the same name", encoding="utf-8")
    assert cli("idea", "intake", name)[0] == 0
    stem, suffix = os.path.splitext(name)
    assert (paths.inbox_done / name).read_text(encoding="utf-8") == "an older file with the same name"
    assert (paths.inbox_done / f"{stem}-2{suffix}").exists()


def test_list_and_show_name_ideas_by_id_with_a_short_gist(cli, new_idea, artifact):
    one = new_idea("Graph neural nets for bird song\nwith a long second line")
    new_idea("Second idea")
    artifact(one, "intake.md", "## Cleaned seed\n\nGraph neural networks for bird song.\n")
    code, out = cli("idea", "list")
    assert code == 0 and out["data"]["total"] == 2 and out["data"]["counts"]["seed"] == 2
    assert out["data"]["ideas"][0]["gist"] == "Graph neural nets for bird song"
    code, shown = cli("idea", "show", one)
    assert code == 0
    names = [a["name"] for a in shown["data"]["artifacts"]]
    assert names[:3] == ["idea.md", "seed.md", "intake.md"]
    assert shown["data"]["seed_path"].endswith(f"{one}/seed.md") and shown["data"]["next"] == "intake"
    assert cli("idea", "list", "--state", "dropped")[1]["data"]["ideas"] == []


def test_unknown_ids_are_not_found(cli):
    code, out = cli("idea", "show", "idea-0042")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"


BAD_IDS = ["../x", "idea-0001/../../y", "\\\\evil\\share\\s.md", "//evil/share/s.md", "42", "idea-01", "idea-0001\n",
           "idea-\u0661\u0662\u0663\u0664", "C:/Windows", ""]


@pytest.mark.parametrize("bad", BAD_IDS)
@pytest.mark.parametrize("action", [("show",), ("next",), ("similar",), ("set", "--mode", "quick"),
                                    ("stage", "brief", "--done")])
def test_an_id_that_is_not_idea_nnnn_never_becomes_a_path(cli, new_idea, bad, action):
    new_idea()
    argv = [action[0], bad, *action[1:]]
    code, out = cli("idea", *argv)
    assert code == 2 and out["error"]["code"] == "USAGE", out


@pytest.fixture
def no_network_look(monkeypatch):
    """Records every path the file system is asked about, so a network path is caught on a mere stat."""
    seen = []
    real_stat, real_realpath = os.stat, os.path.realpath

    def stat(path, *a, **k):
        seen.append(str(path))
        return real_stat(path, *a, **k)

    def realpath(path, *a, **k):
        seen.append(str(path))
        return real_realpath(path, *a, **k)
    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(os.path, "realpath", realpath)
    return seen


@pytest.mark.parametrize("bad", ["../x", "idea-0001/../../y", "\\\\evil\\share\\s.md", "//evil/share/s.md",
                                 "\\\\?\\UNC\\evil\\share\\s.md", "..", "inbox/../config.json"])
def test_intake_refuses_paths_outside_the_inbox_and_never_looks_at_a_network_path(cli, paths, bad,
                                                                                    no_network_look):
    cli("idea", "capture", "a real seed")
    (paths.root / "config.json").write_text("{}", encoding="utf-8")
    code, out = cli("idea", "intake", bad)
    assert code == 2 and out["error"]["code"] in ("USAGE", "NETWORK_PATH"), out
    assert not any("evil" in p for p in no_network_look)
    assert not paths.ideas.exists() or not any(paths.ideas.iterdir())


def test_intake_takes_a_full_path_inside_the_inbox(cli, paths):
    cli("idea", "capture", "by full path")
    full = _inbox_files(paths)[0]
    code, out = cli("idea", "intake", str(full))
    assert code == 0, out


def test_intake_takes_an_inbox_path_relative_to_the_data_folder(tmp_path, monkeypatch):
    """Integration (lead): `demo install` prints seeds as `inbox/<file>`; intake accepts that from any cwd."""
    import json
    from brutal_scholar.cli import main
    data = tmp_path / "data"
    assert main(["config", "init", "--data-dir", str(data), "--json"]) == 0
    assert main(["idea", "capture", "a seed about retrieval", "--data-dir", str(data), "--json"]) == 0
    name = next((data / "inbox").glob("*.md")).name
    monkeypatch.chdir(tmp_path)
    assert main(["idea", "intake", f"inbox/{name}", "--data-dir", str(data), "--json"]) == 0
    assert main(["idea", "intake", "inbox/../../escape.md", "--data-dir", str(data), "--json"]) == 2
