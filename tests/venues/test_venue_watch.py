"""The deadline watch list: its fixed file format, its history, extensions and approaching dates."""
import json

from venuekit import TODAY, edited_conf

from brutal_scholar import venues

ICLR_SRC = "https://github.com/ccfddl/ccf-deadlines/blob/main/conference/AI/iclr.yml"
ICLR_DATES = "https://iclr.cc/Conferences/2027/Dates"


def _history(vpaths):
    if not vpaths.watch_history.exists():
        return []
    return [json.loads(line) for line in vpaths.watch_history.read_text(encoding="utf-8").splitlines()]


def _watch(vpaths):
    return json.loads(vpaths.watch_list.read_text(encoding="utf-8"))


def test_add_takes_ccfddls_dates_into_the_fixed_format(cli, venue_env, vpaths):
    code, out = cli("venue", "watch", "add", "iclr", "--year", "2027")
    assert code == 0 and out["data"]["added"] is True
    doc = _watch(vpaths)
    assert doc["schema"] == 1 and len(doc["venues"]) == 1
    v = doc["venues"][0]
    assert set(v) == {"key", "year", "title", "dates", "timezone", "link", "sources", "updated"}
    assert (v["key"], v["year"], v["title"], v["timezone"]) == ("iclr", 2027, "ICLR", "AoE")
    assert v["link"] == "https://iclr.cc/Conferences/2027"
    assert v["dates"] == {"abstract": "2026-09-18", "paper": "2026-09-25", "notification": "2026-12-16",
                          "conference_start": "2027-04-26", "conference_end": "2027-04-28"}
    assert "rebuttal" not in v["dates"] and "camera_ready" not in v["dates"]   # only from the venue's page
    assert v["sources"] == {name: ICLR_SRC for name in v["dates"]}
    lines = _history(vpaths)
    assert {line["name"] for line in lines} == set(v["dates"])
    assert all(line["kind"] == "added" and line["old"] is None and line["source"] == ICLR_SRC for line in lines)
    assert set(lines[0]) == {"at", "key", "year", "name", "old", "new", "kind", "source"}


def test_adding_twice_changes_nothing(cli, venue_env, vpaths):
    cli("venue", "watch", "add", "neurips", "--year", "2026")
    before = _history(vpaths)
    code, out = cli("venue", "watch", "add", "nips", "--year", "2026")
    assert code == 0 and out["data"]["already_watched"] is True
    assert _history(vpaths) == before and len(_watch(vpaths)["venues"]) == 1


def test_missing_dates_are_absent_never_null(cli, venue_env, vpaths):
    cli("venue", "watch", "add", "acl", "--year", "2027")      # no abstract date in ccfddl
    v = _watch(vpaths)["venues"][0]
    assert "abstract" not in v["dates"] and None not in v["dates"].values()
    assert v["dates"]["paper"] == "2027-01-04"


def test_an_edition_ccfddl_does_not_list_yet_is_watched_and_filled_in_later(cli, venue_env, vpaths, vdata):
    code, out = cli("venue", "watch", "add", "iclr", "--year", "2028")
    assert code == 0 and out["data"]["venue"]["dates"] == {}
    assert any("no 2028 edition" in w for w in out["warnings"])
    conf = edited_conf("iclr", 2027)
    s = next(x for x in conf if x["conference_key"] == "AI/iclr")
    s["confs"].append({"year": 2028, "id": "iclr28", "link": "https://iclr.cc/Conferences/2028",
                       "timeline": [{"deadline": "2027-09-24 23:59:59"}], "timezone": "AoE",
                       "date": "April 24-28, 2028", "place": "Somewhere", "opening": "2028-04-24 08:00:00"})
    result = venues.watch_check(vpaths, vdata(conf=conf), 30, TODAY)
    assert {(c["name"], c["kind"]) for c in result["changes"]} == {
        ("paper", "added"), ("conference_start", "added"), ("conference_end", "added")}
    assert _watch(vpaths)["venues"][0]["dates"]["paper"] == "2027-09-24"


def test_check_records_an_extension_with_both_dates_and_the_source(cli, venue_env, vpaths, vdata):
    cli("venue", "watch", "add", "iclr", "--year", "2027")
    extended = vdata(conf=edited_conf("iclr", 2027, deadline="2026-10-02 23:59:59"))
    result = venues.watch_check(vpaths, extended, 30, TODAY)
    assert len(result["changes"]) == 1
    change = result["changes"][0]
    assert {k: change[k] for k in ("key", "year", "name", "old", "new", "kind", "source")} == {
        "key": "iclr", "year": 2027, "name": "paper", "old": "2026-09-25", "new": "2026-10-02", "kind": "extended",
        "source": ICLR_SRC}
    assert _history(vpaths)[-1] == change
    assert _watch(vpaths)["venues"][0]["dates"]["paper"] == "2026-10-02"
    again = venues.watch_check(vpaths, extended, 30, TODAY)
    assert again["changes"] == []                                    # recorded once


def test_check_records_a_date_moved_earlier(cli, venue_env, vpaths, vdata):
    cli("venue", "watch", "add", "icml", "--year", "2027")
    earlier = vdata(conf=edited_conf("icml", 2027, abstract_deadline="2027-01-10 23:59:59"))
    result = venues.watch_check(vpaths, earlier, 30, TODAY)
    assert [(c["name"], c["kind"], c["old"], c["new"]) for c in result["changes"]] == [
        ("abstract", "moved-earlier", "2027-01-14", "2027-01-10")]


def test_a_date_read_from_the_venue_page_is_never_overwritten(cli, venue_env, vpaths, vdata):
    cli("venue", "watch", "add", "iclr", "--year", "2027")
    code, out = cli("venue", "watch", "set", "iclr", "--year", "2027", "--date", "paper=2026-09-25",
                    "--source", ICLR_DATES)
    assert code == 0 and out["data"]["venue"]["confirmed_on_venue_page"] == ["paper"]
    result = venues.watch_check(vpaths, vdata(conf=edited_conf("iclr", 2027, deadline="2026-10-09 23:59:59")),
                                30, TODAY)
    assert result["changes"] == []
    assert result["conflicts"] == [{"key": "iclr", "year": 2027, "name": "paper", "recorded": "2026-09-25",
                                     "recorded_source": ICLR_DATES, "ccfddl": "2026-10-09",
                                     "ccfddl_source": ICLR_SRC}]
    assert _watch(vpaths)["venues"][0]["dates"]["paper"] == "2026-09-25"


def test_check_lists_approaching_dates_and_hints_at_ccfddls_rebuttal(cli, venue_env, vpaths):
    cli("venue", "watch", "add", "iclr", "--year", "2027")
    cli("venue", "watch", "add", "sec-sc", "--year", "2027")
    cli("venue", "watch", "add", "icml", "--year", "2027")
    code, out = cli("venue", "watch", "check", "--days", "30")
    assert code == 0
    d = out["data"]
    assert [(a["key"], a["name"], a["date"], a["days_left"]) for a in d["approaching"]] == [
        ("sec-sc", "paper", "2026-12-15", 2), ("iclr", "notification", "2026-12-16", 3)]
    assert all(a["confirmed_on_venue_page"] is False for a in d["approaching"])
    assert d["watched"] == 3 and d["changes"] == []
    assert {"key": "iclr", "year": 2027, "name": "rebuttal", "ccfddl": "2026-11-18", "source": ICLR_SRC,
            "todo": "confirm on the venue's dates page, then `venue watch set`"} in d["to_confirm"]
    _, out = cli("venue", "watch", "check", "--days", "40")
    assert ("icml", "abstract", 32) in [(a["key"], a["name"], a["days_left"]) for a in out["data"]["approaching"]]


def test_set_records_camera_ready_with_its_source_and_history(cli, venue_env, vpaths):
    cli("venue", "watch", "add", "iclr", "--year", "2027")
    code, out = cli("venue", "watch", "set", "iclr", "--year", "2027", "--date", "camera_ready=2027-03-01",
                    "--date", "rebuttal=2026-11-18", "--source", ICLR_DATES)
    assert code == 0
    v = _watch(vpaths)["venues"][0]
    assert v["dates"]["camera_ready"] == "2027-03-01" and v["sources"]["camera_ready"] == ICLR_DATES
    assert v["sources"]["paper"] == ICLR_SRC
    set_lines = [line for line in _history(vpaths) if line["kind"] == "set"]
    assert [(x["name"], x["old"], x["new"], x["source"]) for x in set_lines] == [
        ("camera_ready", None, "2027-03-01", ICLR_DATES), ("rebuttal", None, "2026-11-18", ICLR_DATES)]
    _, out = cli("venue", "watch", "list")
    entry = out["data"]["venues"][0]
    assert entry["confirmed_on_venue_page"] == ["camera_ready", "rebuttal"]
    assert entry["next"] == {"name": "notification", "date": "2026-12-16", "days_left": 3}


def test_set_on_a_venue_ccfddl_does_not_list_makes_a_hand_kept_entry(cli, venue_env, vpaths):
    code, out = cli("venue", "watch", "set", "tmlr", "--year", "2027", "--date", "paper=2027-02-01",
                    "--source", "https://jmlr.org/tmlr/", "--title", "TMLR", "--timezone", "AoE")
    assert code == 0
    assert any("ccfddl does not list" in w for w in out["warnings"])
    v = _watch(vpaths)["venues"][0]
    assert v == {**v, "key": "tmlr", "year": 2027, "title": "TMLR", "dates": {"paper": "2027-02-01"},
                 "timezone": "AoE", "link": "https://jmlr.org/tmlr/", "sources": {"paper": "https://jmlr.org/tmlr/"}}


def test_set_on_a_venue_not_yet_watched_adds_it_with_ccfddls_dates(cli, venue_env, vpaths):
    cli("venue", "watch", "set", "neurips", "--year", "2026", "--date", "camera_ready=2026-10-30",
        "--source", "https://neurips.cc/Conferences/2026/Dates")
    v = _watch(vpaths)["venues"][0]
    assert v["key"] == "nips" and v["dates"]["paper"] == "2026-05-07" and v["dates"]["camera_ready"] == "2026-10-30"
    assert {line["kind"] for line in _history(vpaths)} == {"added", "set"}


def test_set_refuses_a_bad_name_date_or_source(cli, venue_env, vpaths):
    for argv in (["--date", "deadline=2027-01-01", "--source", ICLR_DATES],
                 ["--date", "paper=01/02/2027", "--source", ICLR_DATES],
                 ["--date", "paper=2027-02-30", "--source", ICLR_DATES],
                 ["--date", "paper=2027-01-01", "--source", "the website"]):
        code, out = cli("venue", "watch", "set", "iclr", "--year", "2027", *argv)
        assert code == 2 and out["error"]["code"] == "USAGE", argv
    assert not vpaths.watch_list.exists()


def test_a_damaged_watch_list_is_reported_not_overwritten(cli, venue_env, vpaths):
    vpaths.watch_list.parent.mkdir(parents=True, exist_ok=True)
    vpaths.watch_list.write_text("{not json", encoding="utf-8")
    for argv in (("venue", "watch", "list"), ("venue", "watch", "add", "iclr", "--year", "2027")):
        code, out = cli(*argv)
        assert code == 1 and out["error"]["code"] == "BAD_WATCH_LIST"
    assert vpaths.watch_list.read_text(encoding="utf-8") == "{not json"


def test_check_without_ccfddl_still_lists_what_is_close(cli, venue_env, vpaths, monkeypatch):
    from venuekit import DownTransport
    cli("venue", "watch", "set", "tmlr", "--year", "2027", "--date", "paper=2026-12-20",
        "--source", "https://jmlr.org/tmlr/")
    monkeypatch.setattr(venues, "make_transport", lambda paths, config: DownTransport())
    import shutil
    shutil.rmtree(vpaths.venue_cache)
    code, out = cli("venue", "watch", "check")
    assert code == 0
    assert [(a["key"], a["days_left"], a["confirmed_on_venue_page"]) for a in out["data"]["approaching"]] == [
        ("tmlr", 7, True)]
    assert any("could not be fetched" in w for w in out["warnings"])
