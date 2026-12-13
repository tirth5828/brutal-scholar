"""Review Focus 1: every venue command on a fresh, empty data folder gives a result or a clean error."""

READ_ONLY = [("venue", "watch", "list"), ("venue", "watch", "check"), ("venue", "watch", "check", "--days", "7")]


def test_venues_on_an_empty_data_folder(cli, venue_env, data_dir):
    for argv in READ_ONLY:
        code, out = cli(*argv)
        assert code == 0 and out["ok"], argv
    assert cli("venue", "watch", "list")[1]["data"] == {"count": 0, "venues": [],
                                                         "path": (data_dir / "venues" / "watch.json").as_posix()}
    check = cli("venue", "watch", "check")[1]["data"]
    assert (check["watched"], check["changes"], check["approaching"]) == (0, [], [])
    assert venue_env.requests == []                 # an empty watch list needs no venue data at all
    assert not (data_dir / "venues" / "watch.json").exists()
    code, out = cli("venue", "brief", "iclr", "--year", "2027")
    assert code == 0 and out["data"]["exists"] is False
    for argv in (("venue", "find", "neurips"), ("venue", "show", "iclr"), ("venue", "filter", "--within-days", "30"),
                 ("venue", "refresh")):
        code, out = cli(*argv)
        assert code == 0 and out["ok"], argv


def test_venues_on_an_empty_data_folder_with_ccfddl_unreachable(cli, down, data_dir):
    code, out = cli("venue", "find", "neurips")
    assert code == 0 and out["data"]["matches"] == [] and out["data"]["venue_data"]["available"] is False
    assert any("venue refresh" in w for w in out["warnings"])
    code, out = cli("venue", "filter", "--within-days", "30")
    assert code == 0 and out["data"]["venues"] == []
    code, out = cli("venue", "brief", "iclr", "--year", "2027")
    assert code == 0 and out["data"]["path"].endswith("venues/iclr/2027/brief.md")
    code, out = cli("venue", "watch", "check")
    assert code == 0 and out["data"]["watched"] == 0
    for argv in (("venue", "show", "iclr"), ("venue", "refresh"), ("venue", "watch", "add", "iclr", "--year", "2027"),
                 ("venue", "accepted", "iclr", "--year", "2025", "--as-leads")):
        code, out = cli(*argv)
        assert code == 1 and out["ok"] is False and out["error"]["code"] == "VENUE_DATA_UNAVAILABLE", argv
        assert "venue refresh" in out["error"]["fix"]
    assert not any((data_dir / "library").iterdir())             # no lead was added without venue data
    assert not (data_dir / "venues" / "watch.json").exists()


def test_every_venue_command_needs_a_data_folder(cli):
    code, out = cli("venue", "watch", "list", data=False)
    assert code == 3 and out["error"]["code"] == "NOT_SET_UP"
