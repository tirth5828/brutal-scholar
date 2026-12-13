"""`idea queue` and `idea morning`, and every read action on an empty data folder (Review Focus 1)."""
import json
import os
from datetime import date, timedelta

from ideakit import at

from brutal_scholar import ideas
from brutal_scholar.config import Config
from brutal_scholar.fsutil import append_jsonl


def test_ideas_on_an_empty_data_folder(cli, stdin, data_dir):
    for argv in (["inbox"], ["list"], ["queue"], ["morning"], ["vocab"], ["list", "--state", "parked"]):
        code, out = cli("idea", *argv)
        assert code == 0 and out["ok"], (argv, out)
    assert cli("idea", "inbox")[1]["data"]["pending"] == []
    assert cli("idea", "list")[1]["data"]["ideas"] == []
    q = cli("idea", "queue")[1]["data"]
    assert q["waiting"] == [] and q["next"] is None and q["today"]["full_runs_started"] == 0
    m = cli("idea", "morning")[1]["data"]
    assert (m["finished"], m["deadlines"], m["parked_due"], m["new_leads"]) == ([], [], [], [])
    assert m["last_brief"] is None and m["seeds_waiting"] == 0
    assert cli("idea", "vocab")[1]["data"]["terms"] == []
    stdin("an idea that has nothing to compare with")
    code, out = cli("idea", "similar", "-")
    assert code == 0 and out["data"]["results"] == []
    code, out = cli("idea", "show", "idea-0001")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"
    assert not (data_dir / "ideas").exists() and not (data_dir / "inbox").exists()


def test_the_queue_is_in_capture_order_and_skips_finished_and_held_ideas(paths, cli, new_idea, artifact, force):
    started = new_idea("started yesterday")
    artifact(started, "intake.md")
    cli("idea", "stage", started, "intake", "--done")
    held = new_idea("parked one")
    cli("idea", "set", held, "--state", "parked", "--revisit", "2099-01-01")
    finished = new_idea("all done", mode="quick")
    for stage, name in (("intake", "intake.md"), ("prior-work", "prior-work.md"), ("brief", "brief.md")):
        artifact(finished, name)
        cli("idea", "stage", finished, stage, "--done")
    force(started, captured="2026-12-01T08:00:00+00:00")
    cli("idea", "capture", "captured just now")
    data = cli("idea", "queue")[1]["data"]
    kinds = [(w["kind"], w.get("id") or "inbox") for w in data["waiting"]]
    assert kinds == [("idea", started), ("inbox", "inbox")]
    assert data["waiting"][0]["next"] == "prior-work" and data["waiting"][0]["starts_run"] is False
    assert data["waiting"][1]["starts_run"] is True
    assert data["next"]["id"] == started


def test_the_daily_budget_counts_full_runs_started_today(paths, config, new_idea):
    config(idea_daily_runs=2)
    now = at("2026-12-13T15:00")
    today = ideas.local_day(now)
    for n, (t, stage, mode) in enumerate([(now, "intake", "full"), (now, "prior-work", "full"),
                                          (now, "intake", "quick"),
                                          (now - timedelta(days=1), "intake", "full")]):
        append_jsonl(paths.idea_runs, {"at": ideas.iso(t), "id": f"idea-{n + 1:04d}", "stage": stage, "mode": mode})
    q = ideas.queue(paths, Config(idea_daily_runs=2), now)
    assert q["today"] == {"full_runs_started": 1, "quick_runs_started": 1, "budget": 2, "left": 1}
    assert q["may_start_full_run"] is True and q["date"] == today.isoformat()
    append_jsonl(paths.idea_runs, {"at": ideas.iso(now), "id": "idea-0009", "stage": "intake", "mode": "full"})
    with open(paths.idea_runs, "a", encoding="utf-8") as fh:
        fh.write("not json\n")
    q = ideas.queue(paths, Config(idea_daily_runs=2), now)
    assert q["today"]["left"] == 0 and q["may_start_full_run"] is False


def _watch(paths, venues):
    paths.venues.mkdir(parents=True, exist_ok=True)
    paths.watch_list.write_text(json.dumps({"schema": 1, "venues": venues}), encoding="utf-8")


def test_morning_gathers_the_night_from_files_only(paths, new_idea, artifact, entry):
    day = date(2026, 12, 14)
    paths.briefs.mkdir(parents=True)
    last = paths.briefs / "morning-2026-12-13.md"
    last.write_text("yesterday's brief", encoding="utf-8")
    written = at("2026-12-13T12:00").timestamp()
    os.utime(last, (written, written))
    (paths.briefs / "morning-2026-12-14.md").write_text("today's, being rewritten", encoding="utf-8")

    overnight, earlier, due, later = new_idea("overnight"), new_idea("earlier"), new_idea("due"), new_idea("later")
    for name in ("intake.md", "prior-work.md", "brief.md"):
        artifact(overnight, name)
        artifact(earlier, name)
    ideas.checkpoint(paths, ideas.load(paths, earlier), "intake", at("2026-12-13T09:00"))
    ideas.checkpoint(paths, ideas.load(paths, overnight), "intake", at("2026-12-13T22:00"))
    ideas.set_fields(paths, ideas.load(paths, overnight), mode="quick", now=at("2026-12-13T22:01"))
    ideas.checkpoint(paths, ideas.load(paths, overnight), "prior-work", at("2026-12-13T23:00"))
    ideas.checkpoint(paths, ideas.load(paths, overnight), "brief", at("2026-12-14T01:00"))
    ideas.set_fields(paths, ideas.load(paths, due), state="parked", revisit="2026-12-10", now=at("2026-12-01T00:00"))
    ideas.set_fields(paths, ideas.load(paths, later), state="parked", revisit="2026-12-20", now=at("2026-12-01T00:00"))

    _watch(paths, [
        {"key": "iclr", "year": 2027, "title": "ICLR", "link": "https://iclr.cc",
         "dates": {"abstract": "2026-12-20", "paper": "2026-12-28", "notification": "2027-01-30"}},
        {"key": "acl", "year": 2027, "title": "ACL", "dates": {"paper": "2026-12-14", "rebuttal": "2026-12-01",
                                                               "camera_ready": "someday"}},
        {"key": "broken", "dates": "not a dict"}, "not a venue",
    ])
    entry("Lead found overnight", kind="lead", created="2026-12-13T23:30:00+00:00")
    entry("Lead found before the last brief", kind="lead", created="2026-12-13T08:00:00+00:00")
    entry("A reference saved overnight", kind="reference", created="2026-12-13T23:30:00+00:00")

    m = ideas.morning(paths, Config(), day, at("2026-12-14T07:00"))
    assert m["last_brief"].endswith("morning-2026-12-13.md")
    assert [f["id"] for f in m["finished"]] == [overnight]
    assert m["finished"][0]["stages"] == ["intake", "prior-work", "brief"] and m["finished"][0]["brief_ready"]
    assert [(d["key"], d["date_name"], d["days_left"]) for d in m["deadlines"]] == \
        [("acl", "paper", 0), ("iclr", "abstract", 6), ("iclr", "paper", 14)]   # 14 days is still inside
    assert m["deadlines"][1]["link"] == "https://iclr.cc"
    assert [(p["id"], p["days_overdue"]) for p in m["parked_due"]] == [(due, 4)]
    assert [lead["title"] for lead in m["new_leads"]] == ["Lead found overnight"]
    assert m["brief_path"].endswith("briefs/morning-2026-12-14.md")
    assert m["notify"] == "morning brief ready: 2026-12-14" and m["seeds_waiting"] == 1     # `earlier` has stages left


def test_morning_without_an_earlier_brief_looks_back_one_day(paths, new_idea, artifact):
    one = new_idea()
    artifact(one, "intake.md")
    ideas.checkpoint(paths, ideas.load(paths, one), "intake", ideas.local_midnight(date(2026, 12, 13)) +
                     timedelta(hours=3))
    m = ideas.morning(paths, Config(), date(2026, 12, 14), at("2026-12-14T07:00"))
    assert m["last_brief"] is None and [f["id"] for f in m["finished"]] == [one]
    m = ideas.morning(paths, Config(), date(2026, 12, 16), at("2026-12-16T07:00"))
    assert m["finished"] == []


def test_morning_tolerates_a_broken_watch_list(cli, paths):
    paths.venues.mkdir(parents=True)
    paths.watch_list.write_text("{not json", encoding="utf-8")
    code, out = cli("idea", "morning", "--date", "2026-12-14")
    assert code == 0 and out["data"]["deadlines"] == [] and any("watch.json" in w for w in out["warnings"])
    paths.watch_list.write_text('{"schema": 1}', encoding="utf-8")
    code, out = cli("idea", "morning", "--date", "2026-12-14")
    assert code == 0 and out["data"]["deadlines"] == []
    assert cli("idea", "morning", "--date", "tomorrow")[0] == 2
