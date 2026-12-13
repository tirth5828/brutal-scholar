"""venue brief: where the brief lives, its age, and when it is stale."""
from brutal_scholar.records import write_record


def _write(path, written, year=2027, key="iclr"):
    write_record(path, {"key": key, "year": year, "track": "", "written": written,
                        "sources": ["https://iclr.cc/Conferences/2027/CallForPapers"],
                        "official": ["https://iclr.cc/Conferences/2027/CallForPapers"]}, "# ICLR 2027\n")


def test_a_missing_brief_needs_writing(cli, venue_env, data_dir):
    code, out = cli("venue", "brief", "iclr", "--year", "2027")
    assert code == 0
    d = out["data"]
    assert d["path"] == (data_dir / "venues" / "iclr" / "2027" / "brief.md").as_posix()
    assert (d["exists"], d["age_days"], d["stale"], d["needs_writing"], d["reason"]) == (
        False, None, False, True, "no brief yet")
    assert d["in_ccfddl"] is True and d["newest_edition"] == 2027


def test_a_track_gets_its_own_short_folder_and_an_alias_the_canonical_key(cli, venue_env):
    _, out = cli("venue", "brief", "NeurIPS", "--year", "2026", "--track", "Datasets and Benchmarks")
    assert out["data"]["path"].endswith("venues/nips/2026-datasets-and-benchmarks/brief.md")
    assert out["data"]["track"] == "Datasets and Benchmarks"


def test_a_recent_brief_is_fresh(cli, venue_env, data_dir):
    _write(data_dir / "venues" / "iclr" / "2027" / "brief.md", "2026-11-01")
    _, out = cli("venue", "brief", "iclr", "--year", "2027")
    d = out["data"]
    assert (d["exists"], d["written"], d["age_days"], d["stale"], d["needs_writing"], d["reason"]) == (
        True, "2026-11-01", 42, False, False, "fresh")


def test_a_brief_older_than_120_days_is_stale(cli, venue_env, data_dir):
    _write(data_dir / "venues" / "iclr" / "2027" / "brief.md", "2026-07-01")
    _, out = cli("venue", "brief", "iclr", "--year", "2027")
    assert out["data"]["stale"] is True and "older than 120 days" in out["data"]["reason"]


def test_a_brief_is_stale_once_ccfddl_lists_a_newer_edition(cli, venue_env, data_dir):
    _write(data_dir / "venues" / "iclr" / "2026" / "brief.md", "2026-12-01", year=2026)
    _, out = cli("venue", "brief", "iclr", "--year", "2026")
    assert out["data"]["stale"] is True and out["data"]["reason"] == "ccfddl lists a newer edition (2027)"


def test_a_brief_whose_front_matter_is_broken_is_stale(cli, venue_env, data_dir):
    path = data_dir / "venues" / "iclr" / "2027" / "brief.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nkey: [unclosed\n---\nbody\n", encoding="utf-8")
    code, out = cli("venue", "brief", "iclr", "--year", "2027")
    assert code == 0 and out["data"]["stale"] is True and "does not parse" in out["data"]["reason"]


def test_a_venue_ccfddl_does_not_list_keeps_its_own_key(cli, venue_env):
    code, out = cli("venue", "brief", "tmlr", "--year", "2027")
    assert code == 0 and out["data"]["path"].endswith("venues/tmlr/2027/brief.md")
    assert out["data"]["in_ccfddl"] is False and out["data"]["newest_edition"] is None


def test_a_key_that_is_not_a_safe_folder_name_is_refused(cli, venue_env):
    for bad in ("../escape", "a/b", "CON:", "nul", "com1"):
        code, out = cli("venue", "brief", bad, "--year", "2027")
        assert code == 2 and out["error"]["code"] == "USAGE", bad
