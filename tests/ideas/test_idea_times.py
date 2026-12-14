"""Times written with different offsets compare as times, never as strings (dry run of 12/13-14).

`idea stage --done` writes local time with its offset since 9fac903; stages recorded before it hold
UTC. idea-0002 of the dry run ended with forge at 23:30:19+00:00 and lit-review at 20:07:21-05:00
(01:07:21 UTC, later). As strings the lit-review reads earlier, so a string comparison would call it
stale and run it again.
"""
from brutal_scholar import ideas
from brutal_scholar.records import dump_record

DRY_RUN = {"intake": "2026-12-13T19:37:52+00:00", "prior-work": "2026-12-13T19:46:35+00:00",
           "tournament": "2026-12-13T20:08:19+00:00", "forge": "2026-12-13T23:30:19+00:00",
           "lit-review": "2026-12-13T20:07:21-05:00", "brief": "2026-12-13T20:08:40-05:00"}


def test_the_dry_runs_mixed_offsets_leave_the_idea_complete(cli, new_idea, force):
    one = new_idea()
    force(one, stages=dict(DRY_RUN))
    assert DRY_RUN["lit-review"] < DRY_RUN["forge"]              # what a string comparison would see
    code, out = cli("idea", "next", one)
    assert code == 0 and out["data"]["next"] is None and out["data"]["complete"] is True
    assert out["data"]["stale"] is False


def test_a_stage_older_in_time_is_stale_even_when_its_string_sorts_later(cli, new_idea, force):
    one = new_idea()
    stages = dict(DRY_RUN)
    stages["forge"] = "2026-12-13T20:30:00-05:00"               # 01:30 UTC
    stages["lit-review"] = "2026-12-14T01:07:21+00:00"          # 01:07 UTC: before the forge was redone
    stages.pop("brief")
    force(one, stages=stages)
    assert stages["lit-review"] > stages["forge"]                # as strings it looks newer
    out = cli("idea", "next", one)[1]["data"]
    assert out["next"] == "lit-review" and out["stale"] is True


def test_the_queue_orders_capture_times_with_different_offsets_by_the_instant(cli, new_idea, force):
    late, early = new_idea("the later seed"), new_idea("the earlier seed")
    force(late, captured="2026-12-13T19:00:00-05:00")           # 00:00 UTC on the 14th
    force(early, captured="2026-12-13T23:30:00+00:00")
    assert "2026-12-13T19:00:00-05:00" < "2026-12-13T23:30:00+00:00"
    waiting = [w["id"] for w in cli("idea", "queue")[1]["data"]["waiting"] if w["kind"] == "idea"]
    assert waiting.index(early) < waiting.index(late)


def test_waiting_seeds_with_utc_and_local_capture_times_come_back_in_capture_order(cli, paths):
    paths.inbox.mkdir(parents=True, exist_ok=True)
    (paths.inbox / "20261213-190000-aaaa.md").write_text(
        dump_record({"captured": "2026-12-13T19:00:00-05:00", "via": "chat"}) + "\nlater\n", encoding="utf-8")
    (paths.inbox / "20261213-233000-bbbb.md").write_text(
        dump_record({"captured": "2026-12-13T23:30:00+00:00", "via": "chat"}) + "\nearlier\n", encoding="utf-8")
    files = [p["file"] for p in cli("idea", "inbox")[1]["data"]["pending"]]
    assert files == ["20261213-233000-bbbb.md", "20261213-190000-aaaa.md"]


def test_every_time_the_idea_bank_compares_is_parsed():
    """parse_time gives aware datetimes for every form idea.md holds: UTC, an offset, Z, a bare date."""
    a, b = ideas.parse_time(DRY_RUN["forge"]), ideas.parse_time(DRY_RUN["lit-review"])
    assert a < b and (b - a).total_seconds() == 5822
    assert ideas.parse_time("2026-12-13T23:30:19Z") == a
