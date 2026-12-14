"""What the idea bank writes into an idea's folder (fixes from the second dry run, 12/13).

seed.md keeps the seed's bytes and nothing before them; idea.md writes every time in one form;
a redo sets aside every working file of the stages it clears; idea.md counts each stage's
subagent calls.
"""
import re
from datetime import datetime
from pathlib import Path

from brutal_scholar import ideas
from brutal_scholar.records import read_record

DEMO_SEEDS = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "demo" / "seeds"


def _inbox_file(paths, name, raw):
    paths.inbox.mkdir(parents=True, exist_ok=True)
    (paths.inbox / name).write_bytes(raw)
    return name


# -- seed.md ---------------------------------------------------------------------------------------
def test_the_blank_line_after_the_front_matter_is_not_part_of_the_seed(cli, paths):
    raw = (b"---\ncaptured: '2026-12-11T21:14:05+00:00'\nvia: shortcut\n---\n\n"
           b"Does our monitor transfer?\n  second line  \n")
    name = _inbox_file(paths, "20261211-211405-d7dc.md", raw)
    code, out = cli("idea", "intake", name)
    assert code == 0, out
    assert (paths.ideas / out["data"]["id"] / "seed.md").read_bytes() == b"Does our monitor transfer?\n  second line  \n"
    assert (paths.inbox_done / name).read_bytes() == raw                 # the inbox file is kept as it was


def test_a_windows_blank_line_after_the_front_matter_is_not_part_of_the_seed_either(cli, paths):
    raw = b"---\r\ncaptured: '2026-12-11T21:14:05+00:00'\r\nvia: shortcut\r\n---\r\n\r\nLine one\r\nLine two\r\n"
    name = _inbox_file(paths, "20261211-211405-aaaa.md", raw)
    out = cli("idea", "intake", name)[1]["data"]
    assert (paths.ideas / out["id"] / "seed.md").read_bytes() == b"Line one\r\nLine two\r\n"


def test_only_one_line_break_is_the_separator(cli, paths):
    raw = b"---\nvia: chat\n---\n\n\nTwo blank lines: the second is the seed's own\n"
    name = _inbox_file(paths, "20261211-211405-bbbb.md", raw)
    out = cli("idea", "intake", name)[1]["data"]
    assert (paths.ideas / out["id"] / "seed.md").read_bytes() == b"\nTwo blank lines: the second is the seed's own\n"


def test_a_captured_seed_that_starts_with_a_blank_line_keeps_it(cli, paths):
    text = "\nA seed whose first line is empty\n"
    out = cli("idea", "capture", text)[1]["data"]
    taken = cli("idea", "intake", out["file"])[1]["data"]
    assert (paths.ideas / taken["id"] / "seed.md").read_bytes() == text.encode("utf-8")


def test_the_demo_seeds_start_with_their_first_word():
    for seed in sorted(DEMO_SEEDS.glob("*.md")):
        meta, text = ideas.split_capture(seed.read_bytes())
        assert meta and text[:1] not in (b"\n", b"\r"), seed.name


# -- one form of time in idea.md ----------------------------------------------------------------------
def _local_form(value: str) -> bool:
    """True when `value` is a time written as local time with its offset."""
    dt = datetime.fromisoformat(value)
    return dt.tzinfo is not None and value == dt.astimezone().isoformat()


def test_idea_md_writes_every_time_as_local_time_with_its_offset(cli, paths, new_idea, artifact):
    one = new_idea()
    artifact(one, "intake.md")
    code, out = cli("idea", "stage", one, "intake", "--done")
    assert code == 0, out
    assert _local_form(out["data"]["at"])
    cli("idea", "set", one, "--note", "a dated line")
    meta, body = read_record(paths.ideas / one / "idea.md")
    for key in ("created", "updated", "captured"):
        assert _local_form(str(meta[key])), (key, meta[key])
    assert _local_form(str(meta["stages"]["intake"]))
    offset = datetime.fromisoformat(str(meta["updated"])).strftime("%z")
    offset = offset[:3] + ":" + offset[3:]
    lines = [ln for ln in body.splitlines() if ln.startswith("- ")]
    assert lines and all(re.match(r"^- \d{2}:\d{2}[+-]\d{2}:\d{2} ", ln) for ln in lines), lines
    assert all(ln[7:13] == offset for ln in lines), (lines, offset)
    day = datetime.fromisoformat(str(meta["updated"])).date().isoformat()
    assert f"## {day}" in body


def test_an_inbox_file_records_its_capture_time_in_local_time_too(cli, paths):
    out = cli("idea", "capture", "a seed")[1]["data"]
    meta, _ = read_record(paths.inbox / out["file"])
    assert _local_form(str(meta["captured"]))
    taken = cli("idea", "intake", out["file"])[1]["data"]
    idea_meta, _ = read_record(paths.ideas / taken["id"] / "idea.md")
    assert ideas.parse_time(idea_meta["captured"]) == ideas.parse_time(meta["captured"])
    assert _local_form(str(idea_meta["captured"]))


def test_a_utc_time_written_by_an_earlier_version_still_reads(cli, paths, new_idea, artifact, force):
    one = new_idea()
    force(one, stages={"intake": "2026-01-02T19:37:52+00:00"})
    artifact(one, "prior-work.md")
    out = cli("idea", "stage", one, "prior-work", "--done")[1]["data"]
    assert out["next"] == "tournament" and out["stale"] is False


# -- redo sets aside every working file of the stages it clears ------------------------------------------
TOURNAMENT_WORK = ("panel-proposals.json", "panel-round1.json", "panel-round2.json", "panel-ruling.md",
                   "round-1-judgments.json", "round-4-judgments.json", "seat-mad-scientist.json")


def test_redo_sets_aside_the_tournament_and_forge_working_files(cli, paths, new_idea, artifact):
    one = new_idea()
    folder = paths.ideas / one
    for stage, names in (("intake", ["intake.md"]), ("prior-work", ["prior-work.md"]),
                         ("tournament", ["tournament.md"]), ("forge", ["forge.md"])):
        for name in names:
            artifact(one, name)
        assert cli("idea", "stage", one, stage, "--done")[0] == 0
    artifact(one, "tournament.json", "{}")
    for name in TOURNAMENT_WORK:
        artifact(one, name, "{}")
    for rnd in ("c5-r1", "c5-r2"):
        (folder / "forge" / rnd).mkdir(parents=True)
        (folder / "forge" / rnd / "candidate.md").write_text("c5\n", encoding="utf-8")
        (folder / "forge" / rnd / "panel-ruling.md").write_text("ruling\n", encoding="utf-8")
    (folder / "prior-work").mkdir()
    (folder / "prior-work" / "notes.md").write_text("kept with prior-work\n", encoding="utf-8")
    (folder / "my-own-notes.txt").write_text("the researcher's file\n", encoding="utf-8")

    code, out = cli("idea", "set", one, "--redo", "tournament")
    assert code == 0, out
    redo = out["data"]["redo"][0]
    moved = set(redo["set_aside"])
    assert moved == {"tournament.md", "tournament.json", "forge.md", "forge", *TOURNAMENT_WORK}
    old = folder / redo["into_name"]
    assert {p.name for p in old.iterdir()} == moved
    assert (old / "forge" / "c5-r2" / "candidate.md").is_file()
    left = {p.name for p in folder.iterdir()}
    assert left == {"idea.md", "seed.md", "intake.md", "prior-work.md", "prior-work", "my-own-notes.txt", "old"}
    assert out["data"]["next"] == "tournament"


def test_redo_of_prior_work_sets_aside_its_folder_and_every_later_stage(cli, paths, new_idea, artifact):
    one = new_idea()
    folder = paths.ideas / one
    for stage, name in (("intake", "intake.md"), ("prior-work", "prior-work.md")):
        artifact(one, name)
        cli("idea", "stage", one, stage, "--done")
    (folder / "prior-work").mkdir()
    (folder / "prior-work" / "search-1.json").write_text("{}", encoding="utf-8")
    artifact(one, "panel-ruling.md")
    out = cli("idea", "set", one, "--redo", "prior-work")[1]["data"]
    assert set(out["redo"][0]["set_aside"]) == {"prior-work.md", "prior-work", "panel-ruling.md"}
    assert {p.name for p in folder.iterdir()} == {"idea.md", "seed.md", "intake.md", "old"}


# -- subagent calls per stage ---------------------------------------------------------------------------
def test_each_stage_records_its_subagent_calls_by_model(cli, paths, new_idea):
    one = new_idea()
    code, out = cli("idea", "calls", one, "tournament", "24", "--model", "sonnet")
    assert code == 0, out
    cli("idea", "calls", one, "tournament", "4", "--model", "opus")
    out = cli("idea", "calls", one, "forge", "100", "--model", "sonnet")[1]["data"]
    cli("idea", "calls", one, "forge", "50", "--model", "opus")      # a resumed run adds to the tally
    meta, body = read_record(paths.ideas / one / "idea.md")
    assert meta["calls"] == {"tournament": {"sonnet": 24, "opus": 4}, "forge": {"sonnet": 100, "opus": 50}}
    assert "forge: 100 subagent calls on sonnet" in body
    shown = cli("idea", "show", one)[1]["data"]
    assert shown["calls"] == meta["calls"]
    assert shown["calls_total"] == {"calls": 178, "by_model": {"opus": 54, "sonnet": 124},
                                    "by_stage": {"tournament": 28, "forge": 150}}


def test_an_idea_with_no_calls_shows_a_zero_total(cli, new_idea):
    one = new_idea()
    shown = cli("idea", "show", one)[1]["data"]
    assert shown["calls"] == {} and shown["calls_total"] == {"calls": 0, "by_model": {}, "by_stage": {}}


def test_calls_refuse_a_bad_stage_model_or_count(cli, new_idea):
    one = new_idea()
    assert cli("idea", "calls", one, "forge", "0", "--model", "sonnet")[0] == 2
    assert cli("idea", "calls", one, "forge", "-3", "--model", "sonnet")[0] == 2
    assert cli("idea", "calls", one, "forge", "3", "--model", "two words")[0] == 2
    assert cli("idea", "calls", one, "forge", "3")[0] == 2                          # the model is required
    assert cli("idea", "calls", one, "forging", "3", "--model", "sonnet")[0] == 2


def test_a_redo_moves_the_cleared_stages_calls_into_the_notes(cli, paths, new_idea, artifact):
    one = new_idea()
    for stage, name in (("intake", "intake.md"), ("prior-work", "prior-work.md"), ("tournament", "tournament.md")):
        artifact(one, name)
        cli("idea", "stage", one, stage, "--done")
    cli("idea", "calls", one, "tournament", "30", "--model", "sonnet")
    out = cli("idea", "set", one, "--redo", "tournament")[1]["data"]
    meta, body = read_record(paths.ideas / one / "idea.md")
    assert meta["calls"] == {}
    assert any("30 subagent calls" in line and "tournament" in line for line in out["changed"])
    assert "30 subagent calls" in body


# -- the per-run subagent cap (2026-12-13) --------------------------------------------------------------------
def test_show_calls_and_next_give_the_runs_calls_against_the_cap(cli, new_idea):
    one = new_idea()
    assert cli("idea", "show", one)[1]["data"]["calls_cap"] == {"limit": 120, "used": 0, "left": 120}
    assert cli("idea", "next", one)[1]["data"]["calls_cap"] == {"limit": 120, "used": 0, "left": 120}
    out = cli("idea", "calls", one, "tournament", "35", "--model", "sonnet")[1]["data"]
    assert out["calls_cap"] == {"limit": 120, "used": 35, "left": 85}
    out = cli("idea", "calls", one, "forge", "80", "--model", "opus")[1]["data"]
    assert out["calls_cap"] == {"limit": 120, "used": 115, "left": 5}
    out = cli("idea", "calls", one, "forge", "8", "--model", "opus")[1]["data"]     # a last round's retries
    assert out["calls_cap"] == {"limit": 120, "used": 123, "left": 0}               # never below 0
    shown = cli("idea", "show", one)[1]["data"]
    assert shown["calls_cap"]["used"] == shown["calls_total"]["calls"] == 123
    assert cli("idea", "next", one)[1]["data"]["calls_cap"] == shown["calls_cap"]


def test_the_cap_is_the_configs(cli, new_idea):
    one = new_idea()
    cli("idea", "calls", one, "tournament", "30", "--model", "sonnet")
    assert cli("config", "set", "idea_run_subagent_cap", "100")[0] == 0
    want = {"limit": 100, "used": 30, "left": 70}
    assert cli("idea", "show", one)[1]["data"]["calls_cap"] == want
    assert cli("idea", "next", one)[1]["data"]["calls_cap"] == want
    assert cli("idea", "calls", one, "forge", "10", "--model", "opus")[1]["data"]["calls_cap"]["left"] == 60


def test_a_config_without_a_usable_cap_falls_back_to_the_default(paths, new_idea):
    from brutal_scholar.config import Config
    idea = ideas.load(paths, new_idea())
    for value in (None, 0, -4, "lots", True):
        cfg = Config()
        cfg.idea_run_subagent_cap = value
        assert ideas.calls_cap(idea, cfg)["limit"] == 120
    assert ideas.calls_cap(idea)["limit"] == 120
