"""experiment add | list | show | set | schedule | ics, and the bad graphs of Review Focus 5."""
import json

import pytest

from brutal_scholar import experiments


@pytest.fixture
def proj(bs):
    """A project with a deadline 38 days out (2027-01-20)."""
    bs("project", "new", "p", "--title", "Sparse routing", "--deadline", "2027-01-20", "--stage", "experiments")
    return "p"


def add(bs, project, title, *flags):
    return bs("experiment", "add", project, "--title", title, *flags)["experiment"]["id"]


def kinds(sched):
    return [p["kind"] for p in sched["problems"]]


def row(sched, exp_id):
    return next(r for r in sched["experiments"] if r["id"] == exp_id)


def test_experiments_on_an_empty_data_folder(bs, data_dir):
    assert bs("experiment", "list") == {"project": None, "total": 0, "experiments": []}
    assert bs.fail("experiment", "show", "exp-0001")[0] == 1
    assert bs.fail("experiment", "schedule", "p")[0] == 1
    assert bs.fail("experiment", "add", "p", "--title", "T")[0] == 1
    assert not (data_dir / "experiments").exists()


def test_add_list_show_and_set(bs, proj, paths):
    a = add(bs, proj, "Baseline", "--gpu", "A100:4", "--hours", "30", "--memory-gb", "80", "--storage-gb", "50",
            "--supports", "claim 1", "--supports", "claim 2")
    b = add(bs, proj, "Ablation", "--depends", a, "--gpu", "H100", "--start", "2027-01-02", "--end", "2027-01-04")
    assert (a, b) == ("exp-0001", "exp-0002")
    shown = bs("experiment", "show", a)["experiment"]
    assert shown["compute"] == {"gpu_type": "A100", "gpu_count": 4, "hours": 30, "memory_gb": 80}
    assert shown["supports"] == ["claim 1", "claim 2"] and shown["status"] == "planned"
    assert shown["duration_days"] == 2 and shown["duration_source"] == "hours" and shown["notes"] == ""
    second = bs("experiment", "show", b)["experiment"]
    assert second["compute"]["gpu_count"] == 1 and second["duration_days"] == 3 and second["duration_source"] == "dates"
    listed = bs("experiment", "list", "--project", proj)
    assert [e["id"] for e in listed["experiments"]] == [a, b] and listed["experiments"][0]["gpu"] == "A100:4"
    out = bs("experiment", "set", b, "--status", "running", "--depends", "none", "--end", "none")
    assert out["experiment"]["status"] == "running" and out["experiment"]["depends_on"] == []
    assert out["experiment"]["end"] is None and out["experiment"]["start"] == "2027-01-02"


@pytest.mark.parametrize("flags", [("--gpu", "A100:0"), ("--gpu", "A100:x"), ("--gpu", "two words:1"),
                                   ("--hours", "-3"), ("--hours", "0"),
                                   ("--start", "2027-01-05", "--end", "2027-01-01"), ("--start", "Jan 5"),
                                   ("--depends", "../x"), ("--depends", "7"), ("--title", "x" * 201)])
def test_bad_values_are_usage_errors(bs, proj, flags):
    code, err = bs.fail("experiment", "add", proj, "--title", "T", *flags)
    assert code == 2 and err["code"] == "USAGE"


@pytest.mark.parametrize("ref", ["../x", "exp-0001/../../x", "exp-1", "EXP-0001", "exp-0001.md", "exp-0001/x"])
def test_an_id_that_is_not_exp_and_four_digits_is_refused(bs, proj, ref):
    add(bs, proj, "Baseline")
    for argv in (("show", ref), ("set", ref, "--status", "done")):
        code, err = bs.fail("experiment", *argv)
        assert code == 2 and err["code"] == "USAGE"


def test_a_missing_dependency_is_warned_at_add_and_reported_by_schedule(bs, proj):
    a = add(bs, proj, "Probe", "--depends", "exp-0042")
    assert any("exp-0042" in w for w in bs.warnings)
    s = bs("experiment", "schedule", proj)
    assert kinds(s) == ["missing_dependency"] and s["problems"][0]["experiments"] == [a]
    assert row(s, a)["latest_start"] == "2027-01-19"      # the missing edge is ignored, the rest still dates


def test_the_schedule_works_back_from_the_deadline_in_dependency_order(bs, proj):
    a = add(bs, proj, "Data", "--hours", "30")                       # 2 days
    b = add(bs, proj, "Train", "--depends", a, "--hours", "50")      # 3 days
    c = add(bs, proj, "Eval", "--depends", b, "--hours", "24")       # 1 day
    d = add(bs, proj, "Plots", "--depends", a)                       # no hours: 1 day
    s = bs("experiment", "schedule", proj)
    assert s["deadline"] == "2027-01-20" and s["deadline_source"] == "project" and s["days_left"] == 38
    assert s["order"] == [a, b, c, d] and s["problems"] == []          # dependency order, lowest id first
    assert (row(s, c)["latest_start"], row(s, c)["latest_finish"]) == ("2027-01-19", "2027-01-19")
    assert (row(s, b)["latest_start"], row(s, b)["latest_finish"]) == ("2027-01-16", "2027-01-18")
    assert row(s, d)["latest_start"] == "2027-01-19"
    assert (row(s, a)["latest_start"], row(s, a)["duration_days"]) == ("2027-01-14", 2)   # min(01-16, 01-19) - 2
    assert row(s, a)["earliest_start"] == "2026-12-13" and row(s, b)["earliest_start"] == "2026-12-15"
    assert row(s, a)["slack_days"] == 32 and row(s, a)["planned_from"] == "latest"


@pytest.mark.parametrize("hours,days", [(0.5, 1), (24, 1), (25, 2), (72, 3), (None, 1)])
def test_hours_become_days_rounded_up_and_at_least_one(hours, days):
    e = {"compute": {"hours": hours}, "start": None, "end": None}
    assert experiments.duration(e)[0] == days


def test_a_cycle_is_reported_with_its_members_and_never_loops(bs, proj):
    a = add(bs, proj, "A")
    b = add(bs, proj, "B", "--depends", a)
    c = add(bs, proj, "C", "--depends", b)
    bs("experiment", "set", a, "--depends", c)
    before = add(bs, proj, "Feeds the cycle")
    bs("experiment", "set", a, "--depends", c, "--depends", before)
    selfish = add(bs, proj, "Self", "--depends", "exp-0005")
    assert any("itself" in w for w in bs.warnings)
    s = bs("experiment", "schedule", proj)
    cycles = [p for p in s["problems"] if p["kind"] == "cycle"]
    assert [p["experiments"] for p in cycles] == [[a, b, c], [selfish]]
    assert all(row(s, i)["in_cycle"] and row(s, i)["latest_start"] is None for i in (a, b, c, selfish))
    assert row(s, before)["latest_start"] is None         # it comes before a cycle: no date can be computed
    assert set(s["order"]) == {a, b, c, before, selfish}


def test_no_deadline_is_a_problem_and_the_rest_still_reports(bs):
    bs("project", "new", "q", "--title", "No date")
    a = add(bs, "q", "Run", "--gpu", "A100:2", "--hours", "10", "--storage-gb", "5")
    s = bs("experiment", "schedule", "q")
    assert kinds(s) == ["no_deadline"] and "dates cannot be computed" in s["problems"][0]["message"]
    assert s["deadline"] is None and row(s, a)["latest_start"] is None and row(s, a)["planned_start"] is None
    assert s["totals"]["gpu_hours"] == {"A100": 20} and s["totals"]["storage_gb"] == 5


def test_a_project_with_nothing_open_reports_no_date_problem(bs):
    bs("project", "new", "q", "--title", "Done work")
    a = add(bs, "q", "Run")
    bs("experiment", "set", a, "--status", "done")
    assert bs("experiment", "schedule", "q")["problems"] == []


def test_a_past_deadline_is_one_problem_and_every_open_experiment_is_late(bs):
    bs("project", "new", "q", "--title", "Late", "--deadline", "2026-12-01")
    a = add(bs, "q", "Run")
    b = add(bs, "q", "Then", "--depends", a)
    s = bs("experiment", "schedule", "q")
    assert kinds(s) == ["deadline_past"] and s["days_left"] == -12
    assert row(s, a)["cannot_be_met"] and row(s, b)["cannot_be_met"]


def test_a_start_before_today_cannot_be_met(bs):
    bs("project", "new", "q", "--title", "Tight", "--deadline", "2026-12-16")
    a = add(bs, "q", "Long run", "--hours", "120")          # 5 days, 3 days left
    s = bs("experiment", "schedule", "q")
    assert kinds(s) == ["cannot_be_met"] and s["problems"][0]["experiments"] == [a]
    assert row(s, a)["latest_start"] == "2026-12-11" and row(s, a)["cannot_be_met"] is True


def test_a_running_experiment_is_never_flagged_as_cannot_be_met(bs):
    bs("project", "new", "q", "--title", "Tight", "--deadline", "2026-12-16")
    a = add(bs, "q", "Long run", "--hours", "120", "--start", "2026-12-10")
    bs("experiment", "set", a, "--status", "running")
    assert "cannot_be_met" not in kinds(bs("experiment", "schedule", "q"))


def test_explicit_dates_after_the_latest_finish_are_a_late_plan(bs, proj):
    a = add(bs, proj, "Too late", "--start", "2027-01-19", "--end", "2027-01-21")
    s = bs("experiment", "schedule", proj)
    assert kinds(s) == ["late_plan"] and row(s, a)["planned_start"] == "2027-01-19"
    assert row(s, a)["planned_from"] == "record"


def test_two_open_experiments_on_the_same_gpu_type_and_days_overlap(bs, proj):
    a = add(bs, proj, "A", "--gpu", "A100:4", "--hours", "48")
    b = add(bs, proj, "B", "--gpu", "a100:2", "--hours", "24")
    c = add(bs, proj, "C", "--gpu", "H100:8", "--hours", "24")
    s = bs("experiment", "schedule", proj)
    overlaps = [p for p in s["problems"] if p["kind"] == "gpu_overlap"]
    assert [sorted(p["experiments"]) for p in overlaps] == [[a, b]]
    assert "2027-01-19" in overlaps[0]["message"] and c not in overlaps[0]["experiments"]
    bs("experiment", "set", b, "--status", "dropped")
    assert "gpu_overlap" not in kinds(bs("experiment", "schedule", proj))


def test_totals_count_gpu_hours_by_type_and_storage(bs, proj):
    a = add(bs, proj, "A", "--gpu", "A100:4", "--hours", "10", "--storage-gb", "100")
    add(bs, proj, "B", "--gpu", "A100:1", "--hours", "6", "--storage-gb", "20.5")
    add(bs, proj, "C", "--gpu", "H100:2", "--hours", "3", "--memory-gb", "80")
    d = add(bs, proj, "D", "--gpu", "H100:8", "--hours", "100", "--storage-gb", "999")
    add(bs, proj, "E", "--hours", "5")
    bs("experiment", "set", a, "--status", "done")
    bs("experiment", "set", d, "--status", "dropped")
    t = bs("experiment", "schedule", proj)["totals"]
    assert t["gpu_hours"] == {"A100": 46, "H100": 6} and t["gpu_hours_remaining"] == {"A100": 6, "H100": 6}
    assert t["storage_gb"] == 120.5 and t["other_hours"] == 5 and t["memory_gb_peak"] == 80
    assert t["by_status"] == {"planned": 3, "ready": 0, "running": 0, "done": 1, "failed": 0, "dropped": 1}


def test_a_dependency_that_is_done_is_satisfied_and_one_that_is_dropped_is_a_problem(bs, proj):
    a = add(bs, proj, "A")
    b = add(bs, proj, "B")
    c = add(bs, proj, "C", "--depends", a, "--depends", b)
    bs("experiment", "set", a, "--status", "done")
    bs("experiment", "set", b, "--status", "dropped")
    s = bs("experiment", "schedule", proj)
    assert kinds(s) == ["dropped_dependency"] and row(s, c)["latest_start"] == "2027-01-19"


def test_the_deadline_falls_back_to_the_watched_paper_date(bs, write_watch):
    write_watch({"key": "iclr", "year": 2027, "title": "ICLR",
                 "dates": {"abstract": "2026-12-17", "paper": "2026-12-20", "notification": "2027-03-20"}})
    bs("project", "new", "q", "--title", "Watched", "--venue", "iclr:2027")
    a = add(bs, "q", "Run")
    s = bs("experiment", "schedule", "q")
    assert s["deadline"] == "2026-12-20" and s["deadline_source"] == "ICLR 2027 paper deadline"
    assert row(s, a)["latest_start"] == "2026-12-19"


def test_status_json_in_the_results_folder_overrides_the_record(bs, proj, tmp_path):
    a = add(bs, proj, "Train")
    results = tmp_path / "runs" / "train"
    results.mkdir(parents=True)
    (results / "status.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")
    bs("experiment", "set", a, "--results", results)
    shown = bs("experiment", "show", a)["experiment"]
    assert (shown["status"], shown["status_record"], shown["status_source"]) == ("running", "planned", "results")
    out = bs("experiment", "set", a, "--status", "done")
    assert out["experiment"]["status"] == "running" and any("overrides" in w for w in bs.warnings)
    (results / "status.json").write_text('{"status": "exploded"}', encoding="utf-8")
    shown = bs("experiment", "show", a)["experiment"]
    assert shown["status"] == "done" and any("no known status" in w for w in bs.warnings)


@pytest.mark.parametrize("unc", ["\\\\host\\share\\run", "//host/share/run"])
def test_a_network_results_path_is_refused_and_never_read(bs, proj, paths, unc, monkeypatch):
    a = add(bs, proj, "Train")
    code, err = bs.fail("experiment", "set", a, "--results", unc)
    assert code == 2 and "UNC" in err["message"]
    f = paths.experiments / f"{a}.md"                     # a hand edit puts one in the record anyway
    f.write_text(f.read_text(encoding="utf-8").replace("results: null", f"results: '{unc}'"), encoding="utf-8")
    opened = []
    monkeypatch.setattr(experiments, "read_text", lambda p: opened.append(p) or "{}")
    shown = bs("experiment", "show", a)["experiment"]
    assert shown["status"] == "planned" and opened == [] and any("UNC" in w for w in bs.warnings)
    assert bs.fail("experiment", "ics", proj, "-o", unc)[0] == 2


def test_ics_is_rfc5545_with_crlf_folded_lines_and_stable_uids(bs, proj, paths, tmp_path):
    a = add(bs, proj, "Baseline; long title, with commas and a very long tail that must be folded somewhere",
            "--gpu", "A100:4", "--hours", "30")
    b = add(bs, proj, "Ablation", "--depends", a, "--hours", "50")
    out = bs("experiment", "ics", proj)
    assert out["events"] == 3 and out["skipped"] == []
    raw = (paths.experiments / "ics" / "p.ics").read_bytes()
    assert raw.startswith(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and raw.endswith(b"END:VCALENDAR\r\n")
    assert b"\n" not in raw.replace(b"\r\n", b"")
    lines = raw.split(b"\r\n")[:-1]
    assert all(len(line) <= 75 for line in lines)
    text = raw.decode("utf-8").replace("\r\n ", "")          # unfold
    assert f"UID:{a}.p@brutal-scholar" in text and f"UID:{b}.p@brutal-scholar" in text
    assert "UID:deadline.p@brutal-scholar" in text and "DTSTAMP:20261213T000000Z" in text
    assert "DTSTART;VALUE=DATE:20270115\r\nDTEND;VALUE=DATE:20270117" in text     # 2 days, end exclusive
    assert "DTSTART;VALUE=DATE:20270120\r\nDTEND;VALUE=DATE:20270121" in text     # the deadline itself
    assert "Baseline\\; long title\\, with commas" in text
    assert text.count("BEGIN:VEVENT") == text.count("END:VEVENT") == 3
    again = bs("experiment", "ics", proj, "-o", tmp_path / "cal")
    assert (tmp_path / "cal" / "p.ics").read_bytes() == raw and again["path"].endswith("cal/p.ics")


def test_ics_without_any_date_writes_no_file(bs, paths):
    bs("project", "new", "q", "--title", "No date")
    add(bs, "q", "Run")
    out = bs("experiment", "ics", "q")
    assert out["path"] is None and out["events"] == 0 and "no_deadline" in [p["kind"] for p in out["problems"]]
    assert not (paths.experiments / "ics").exists()
