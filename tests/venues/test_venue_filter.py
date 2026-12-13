"""venue filter: Config.venue_constraints merged with the flags, ranks A* > A > B > C, never a guessed fee."""
import json

from brutal_scholar.config import Config, save_config
from brutal_scholar.paths import DataPaths


def _keys(out):
    return [v["key"] for v in out["data"]["venues"]]


def test_within_days_keeps_venues_with_an_open_round_soon_enough(cli, venue_env):
    code, out = cli("venue", "filter", "--within-days", "30")
    assert code == 0 and _keys(out) == ["sec-sc", "acl"]          # soonest first
    acl = out["data"]["venues"][1]["next_deadline"]
    assert (acl["date"], acl["days_left"], acl["name"], acl["round"]) == ("2027-01-04", 22, "paper", "ARR Submission")
    assert out["data"]["excluded"] == {"no open deadline within 30 days": 10}
    _, out = cli("venue", "filter", "--within-days", "40")
    assert _keys(out) == ["sec-sc", "acl", "icml", "sigir"]


def test_rank_floors_compare_a_star_above_a_above_b_above_c(cli, venue_env):
    _, out = cli("venue", "filter", "--within-days", "40", "--rank-floor", "A*")
    assert _keys(out) == ["acl", "icml", "sigir"]                  # SEC (IFIP) has no CORE rank in ccfddl
    _, out = cli("venue", "filter", "--rank-floor", "B", "--field", "AI", "--ccf-floor", "A")
    keys = _keys(out)
    assert "emnlp" not in keys and {"iclr", "icml", "acl"} <= set(keys)   # EMNLP is CCF B
    _, out = cli("venue", "filter", "--ccf-floor", "C", "--field", "SC")
    assert _keys(out) == ["sec-sc"]


def test_configured_constraints_apply_and_a_flag_wins(cli, venue_env, data_dir):
    paths = DataPaths(data_dir)
    save_config(paths, Config(venue_constraints={"within_days": 10, "max_fee_usd": 600, "open_access": True}))
    _, out = cli("venue", "filter")
    d = out["data"]
    assert _keys(out) == ["sec-sc"] and d["constraints"]["within_days"] == 10
    _, out = cli("venue", "filter", "--within-days", "40")
    assert out["data"]["constraints"]["within_days"] == 40 and len(_keys(out)) == 4


def test_fees_and_open_access_are_unknown_never_guessed(cli, venue_env, data_dir):
    save_config(DataPaths(data_dir), Config(venue_constraints={"max_fee_usd": 600, "open_access": True}))
    _, out = cli("venue", "filter", "--within-days", "40")
    d = out["data"]
    assert len(d["venues"]) == 4                                   # nothing dropped on a fee nobody knows
    assert all(v["fee_usd"] == "unknown" and v["open_access"] == "unknown" for v in d["venues"])
    assert {u["constraint"] for u in d["unchecked"]} == {"max_fee_usd", "open_access"}
    assert all("registration page" in u["why"] or "publication terms" in u["why"] for u in d["unchecked"])


def test_virtual_keeps_only_venues_whose_place_says_so(cli, venue_env):
    _, out = cli("venue", "filter", "--virtual", "--field", "AI")
    assert _keys(out) == ["emnlp"]                                  # its last edition: "Budapest, Hungary (Hybrid)"
    assert out["data"]["venues"][0]["virtual_option"] == "listed"
    assert any("no virtual option known" in r for r in out["data"]["excluded"])


def test_each_venue_shows_its_latest_rate_with_source_and_its_turnaround(cli, venue_env):
    _, out = cli("venue", "filter", "--within-days", "40")
    icml = next(v for v in out["data"]["venues"] if v["key"] == "icml")
    rate = icml["acceptance_latest"]
    assert rate["source"] and isinstance(rate["submitted"], int) and isinstance(rate["accepted"], int)
    assert icml["turnaround"] == {"days": 101, "how": "ccfddl's decision date minus its paper deadline"}
    assert icml["source"].endswith("conference/AI/icml.yml")
    text = json.dumps(out["data"]).lower()
    for word in ("chance", "probability", "likelihood"):
        assert word not in text


def test_unknown_or_bad_configured_constraints_are_named_and_ignored(cli, venue_env, data_dir):
    save_config(DataPaths(data_dir), Config(venue_constraints={"within_days": "soon", "rank_floor": "Q1",
                                                               "colour": "blue"}))
    code, out = cli("venue", "filter")
    assert code == 0
    joined = " ".join(out["warnings"])
    assert "colour" in joined and "Q1" in joined and "soon" in joined
    assert out["data"]["constraints"] == {}


def test_limit_caps_the_list_and_says_so(cli, venue_env):
    _, out = cli("venue", "filter", "--limit", "2")
    assert len(out["data"]["venues"]) == 2 and out["data"]["truncated"] is True
    assert out["data"]["total_passing"] == 12
