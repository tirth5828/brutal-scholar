"""`idea set`: the lifecycle rules, and nothing is ever deleted."""
import pytest

from brutal_scholar import ideas
from brutal_scholar.records import read_record

# The arguments each target state needs, so the table test checks only whether the move is allowed.
NEEDS = {"parked": ["--revisit", "2099-01-01"], "dropped": ["--reason", "a closer paper exists"],
         "promoted": ["--project", "zebra-collars"]}


@pytest.mark.parametrize("start", ideas.STATES)
@pytest.mark.parametrize("target", ideas.STATES)
def test_the_move_table(cli, new_idea, force, paths, start, target):
    one = new_idea()
    force(one, state=start, revisit="2099-01-01" if start == "parked" else None,
          drop_reason="old reason" if start == "dropped" else None,
          projects=["zebra-collars"] if start == "promoted" else [])
    code, out = cli("idea", "set", one, "--state", target, *NEEDS.get(target, []))
    allowed = target == start or target in ideas.MOVES[start]
    assert (code == 0) == allowed, out
    meta, _ = read_record(paths.ideas / one / "idea.md")
    if allowed:
        assert meta["state"] == target
    else:
        assert code == 2 and out["error"]["fix"] and meta["state"] == start


def test_work_moves_forward_and_never_back(cli, new_idea, force):
    one = new_idea()
    assert cli("idea", "set", one, "--state", "researched")[0] == 0
    assert cli("idea", "set", one, "--state", "forged")[0] == 0
    code, out = cli("idea", "set", one, "--state", "researched")
    assert code == 2 and "cannot move to researched" in out["error"]["message"]
    assert cli("idea", "set", one, "--state", "seed")[0] == 2


def test_parking_needs_a_valid_revisit_date(cli, new_idea):
    one = new_idea()
    code, out = cli("idea", "set", one, "--state", "parked")
    assert code == 2 and "--revisit" in out["error"]["fix"]
    assert cli("idea", "set", one, "--state", "parked", "--revisit", "next week")[0] == 2
    assert cli("idea", "set", one, "--state", "parked", "--revisit", "2027-02-30")[0] == 2
    code, out = cli("idea", "set", one, "--state", "parked", "--revisit", "2099-03-01")
    assert code == 0 and out["data"]["state"] == "parked" and out["data"]["revisit"] == "2099-03-01"
    code, out = cli("idea", "set", one, "--revisit", "2099-04-01")          # a parked idea gets a new date
    assert code == 0 and out["data"]["revisit"] == "2099-04-01"


def test_a_revisit_date_in_the_past_is_kept_with_a_warning(cli, new_idea):
    one = new_idea()
    code, out = cli("idea", "set", one, "--state", "parked", "--revisit", "2001-01-01")
    assert code == 0 and any("passed" in w for w in out["warnings"])


def test_dropping_needs_a_reason(cli, new_idea):
    one = new_idea()
    code, out = cli("idea", "set", one, "--state", "dropped")
    assert code == 2 and "--reason" in out["error"]["fix"]
    assert cli("idea", "set", one, "--state", "dropped", "--reason", "   ")[0] == 2
    code, out = cli("idea", "set", one, "--state", "dropped", "--reason", "Smith 2024 did exactly this")
    assert code == 0 and out["data"]["drop_reason"] == "Smith 2024 did exactly this"


def test_revisit_and_reason_belong_to_parking_and_dropping(cli, new_idea):
    one = new_idea()
    assert cli("idea", "set", one, "--revisit", "2099-01-01")[0] == 2
    assert cli("idea", "set", one, "--reason", "why")[0] == 2
    assert cli("idea", "set", one, "--state", "researched", "--revisit", "2099-01-01")[0] == 2


def test_promoting_needs_research_and_a_project(cli, new_idea, paths):
    one = new_idea()
    code, out = cli("idea", "set", one, "--state", "promoted", "--project", "zebra-collars")
    assert code == 2                                   # a seed is not promoted before it is researched
    cli("idea", "set", one, "--state", "researched")
    code, out = cli("idea", "set", one, "--state", "promoted")
    assert code == 2 and "project new" in out["error"]["fix"]
    assert cli("idea", "set", one, "--state", "promoted", "--project", "../escape")[0] == 2
    code, out = cli("idea", "set", one, "--state", "promoted", "--project", "zebra-collars")
    assert code == 0 and out["data"]["state"] == "promoted" and out["data"]["projects"] == ["zebra-collars"]
    assert any("no project record" in w for w in out["warnings"])
    (paths.projects / "bird-song").mkdir(parents=True)
    (paths.projects / "bird-song" / "project.md").write_text("---\nid: bird-song\n---\n", encoding="utf-8")
    code, out = cli("idea", "set", one, "--project", "bird-song")
    assert code == 0 and out["data"]["projects"] == ["zebra-collars", "bird-song"] and out["warnings"] == []


def test_a_reopen_is_the_only_way_out_and_keeps_the_old_reason_in_the_notes(cli, new_idea, paths):
    one = new_idea()
    cli("idea", "set", one, "--state", "dropped", "--reason", "Jones 2023 table 2 already shows it")
    assert cli("idea", "set", one, "--state", "researched")[0] == 2
    code, out = cli("idea", "set", one, "--state", "seed")
    assert code == 0 and out["data"]["state"] == "seed" and out["data"]["drop_reason"] is None
    meta, body = read_record(paths.ideas / one / "idea.md")
    assert meta["drop_reason"] is None
    assert "Jones 2023 table 2 already shows it" in body and "state dropped -> seed" in body
    assert cli("idea", "set", one, "--state", "researched")[0] == 0


def test_a_parked_idea_can_be_dropped_and_its_date_goes_to_the_notes(cli, new_idea, paths):
    one = new_idea()
    cli("idea", "set", one, "--state", "parked", "--revisit", "2099-01-01")
    code, out = cli("idea", "set", one, "--state", "dropped", "--reason", "the venue closed")
    assert code == 0 and out["data"]["revisit"] is None
    _, body = read_record(paths.ideas / one / "idea.md")
    assert "parked until 2099-01-01" in body


def test_nothing_is_ever_deleted(cli, new_idea, paths, artifact):
    one = new_idea("The seed, exactly.\n")
    artifact(one, "intake.md", "## Cleaned seed\n\nThe seed.\n")
    before = {p.name: p.read_bytes() for p in (paths.ideas / one).iterdir()}
    cli("idea", "set", one, "--state", "dropped", "--reason", "r")
    cli("idea", "set", one, "--state", "seed")
    cli("idea", "set", one, "--state", "parked", "--revisit", "2099-01-01")
    after = {p.name: p.read_bytes() for p in (paths.ideas / one).iterdir()}
    assert set(after) == set(before)
    assert after["seed.md"] == before["seed.md"] == b"The seed, exactly.\n"
    assert after["intake.md"] == before["intake.md"]
    assert cli("idea", "list")[1]["data"]["counts"]["parked"] == 1


def test_set_with_nothing_to_change_is_a_usage_error(cli, new_idea):
    code, out = cli("idea", "set", new_idea())
    assert code == 2 and "--state" in out["error"]["fix"]


def test_notes_go_under_todays_date(cli, new_idea, paths):
    one = new_idea()
    cli("idea", "set", one, "--note", "Evidence: Lee 2025, section 4, solves the hard case.")
    cli("idea", "set", one, "--mode", "quick")
    _, body = read_record(paths.ideas / one / "idea.md")
    today = ideas.local_day(ideas.utc_now()).isoformat()
    assert body.count(f"## {today}") == 1
    assert "Evidence: Lee 2025, section 4" in body and "mode full -> quick" in body
    assert cli("idea", "set", one, "--note", "  ")[0] == 2
