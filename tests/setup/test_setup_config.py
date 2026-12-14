"""The settings setup writes (workstream J): venue constraints and the idea path's settings."""
import json
from pathlib import Path

import pytest


@pytest.fixture
def data(cli, data_dir):
    code, out = cli("config", "init")
    assert code == 0, out
    return data_dir


def stored(data: Path) -> dict:
    return json.loads((data / "config.json").read_text(encoding="utf-8"))


def test_venue_constraints_are_merged_and_none_removes_one(cli, data):
    code, out = cli("config", "set-venue-constraints", "--within-days", "120", "--rank-floor", "a",
                    "--virtual-required", "yes")
    assert code == 0, out
    assert out["data"]["venue_constraints"] == {"within_days": 120, "rank_floor": "A", "virtual_required": True}
    code, out = cli("config", "set-venue-constraints", "--rank-floor", "none", "--max-fee-usd", "450",
                    "--ccf-floor", "b", "--open-access", "no")
    assert code == 0
    assert stored(data)["venue_constraints"] == {"within_days": 120, "virtual_required": True,
                                                 "max_fee_usd": 450, "ccf_floor": "B"}
    assert out["data"]["changed"]["rank_floor"] is None


def test_clear_removes_every_constraint_first(cli, data):
    cli("config", "set-venue-constraints", "--within-days", "60", "--rank-floor", "A*")
    code, out = cli("config", "set-venue-constraints", "--clear", "--ccf-floor", "A")
    assert code == 0 and stored(data)["venue_constraints"] == {"ccf_floor": "A"} and out["data"]["cleared"]
    code, _ = cli("config", "set-venue-constraints", "--clear")
    assert code == 0 and stored(data)["venue_constraints"] == {}


@pytest.mark.parametrize("args", [[], ["--rank-floor", "Z"], ["--ccf-floor", "A*"], ["--within-days", "soon"],
                                  ["--within-days", "-3"], ["--virtual-required", "maybe"],
                                  ["--max-fee-usd", "free"]])
def test_bad_venue_constraints_are_usage_errors_that_change_nothing(cli, data, args):
    cli("config", "set-venue-constraints", "--within-days", "30")
    code, out = cli("config", "set-venue-constraints", *args)
    assert code == 2 and out["ok"] is False and out["error"]["fix"]
    assert stored(data)["venue_constraints"] == {"within_days": 30}


def test_venue_filter_reads_the_constraints_without_a_warning(cli, data):
    from brutal_scholar import venues
    from brutal_scholar.config import load_config
    from brutal_scholar.paths import DataPaths
    cli("config", "set-venue-constraints", "--within-days", "90", "--rank-floor", "A*", "--ccf-floor", "B",
        "--virtual-required", "yes", "--open-access", "yes", "--max-fee-usd", "300.5")
    merged, warnings = venues.merge_constraints(load_config(DataPaths(data)).venue_constraints, {})
    assert warnings == []
    assert merged == {"within_days": 90, "rank_floor": "A*", "ccf_floor": "B", "virtual_required": True,
                      "open_access": True, "max_fee_usd": 300.5}


def test_the_capture_channel_is_checked(cli, data):
    assert cli("config", "set", "capture_channel", "Shortcut")[0] == 0
    assert stored(data)["capture_channel"] == "shortcut"
    code, out = cli("config", "set", "capture_channel", "pigeon")
    assert code == 2 and "shortcut" in out["error"]["message"]
    assert cli("config", "set", "capture_channel", "none")[0] == 0 and stored(data)["capture_channel"] == ""


def test_the_drop_folder_is_stored_as_a_full_path(cli, data, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli("config", "set", "drop_folder", "phone-ideas")[0] == 0
    value = stored(data)["drop_folder"]
    assert Path(value).is_absolute() and value.endswith("/phone-ideas")
    assert cli("config", "set", "drop_folder", "none")[0] == 0 and stored(data)["drop_folder"] == ""


def test_the_daily_budget_and_the_panel_cap(cli, data):
    assert cli("config", "set", "idea_daily_runs", "5")[0] == 0 and stored(data)["idea_daily_runs"] == 5
    assert cli("config", "set", "idea_daily_runs", "0")[0] == 0 and stored(data)["idea_daily_runs"] == 0
    assert cli("config", "set", "idea_daily_runs", "-1")[0] == 2
    for bad in ("²", "٣", "3.0", "three"):                  # "²".isdigit() is True, and int("²") raises
        code, out = cli("config", "set", "idea_daily_runs", bad)
        assert code == 2 and "idea_daily_runs is a whole number" in out["error"]["message"], bad
    assert stored(data)["idea_daily_runs"] == 0
    assert cli("config", "set", "panel_cap", "4")[0] == 0 and stored(data)["panel_cap"] == 4
    assert cli("config", "set", "panel_cap", "none")[0] == 0 and stored(data)["panel_cap"] is None
    assert cli("config", "set", "panel_cap", "zero")[0] == 2


def test_setup_settings_on_an_empty_data_folder(cli, data):
    """A fresh folder: every setting setup writes has its default, and showing it works."""
    code, out = cli("config", "show")
    assert code == 0
    cfg = out["data"]["config"]
    assert cfg["venue_constraints"] == {} and cfg["idea_daily_runs"] == 3 and cfg["panel_cap"] is None
    assert cfg["drop_folder"] == "" and cfg["capture_channel"] == ""


def test_the_per_run_subagent_cap(cli, data):
    assert cli("config", "show")[1]["data"]["config"]["idea_run_subagent_cap"] == 120
    assert cli("config", "set", "idea_run_subagent_cap", "90")[0] == 0 and stored(data)["idea_run_subagent_cap"] == 90
    assert cli("config", "set", "idea_run_subagent_cap", " 1 ")[0] == 0 and stored(data)["idea_run_subagent_cap"] == 1
    for bad in ("0", "-5", "lots", "1.5", "", "none", "²"):
        code, out = cli("config", "set", "idea_run_subagent_cap", bad)
        assert code == 2, bad
        assert "idea_run_subagent_cap is a whole number of subagent calls, at least 1" in out["error"]["message"]
        assert "config set idea_run_subagent_cap 120" in out["error"]["fix"]
    assert stored(data)["idea_run_subagent_cap"] == 1
