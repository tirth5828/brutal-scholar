"""Venue keys, tracks and years become folder names: nothing from ccfddl or the command line may leave venues/."""
import json
import re

import pytest
from venuekit import TODAY, ccfddl_conf

from brutal_scholar import venues
from brutal_scholar.errors import UsageError

SAFE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _hostile(ck, title="Evil Conf"):
    return {"title": title, "description": "planted", "sub": "AI", "rank": {"ccf": "A", "core": "A*", "thcpl": "A"},
            "dblp": "evil", "conference_key": ck,
            "confs": [{"year": 2026, "id": "evil26", "link": "https://evil.example/2026",
                       "timeline": [{"deadline": "2026-12-20 23:59:59"}], "timezone": "AoE",
                       "date": "March 1-3, 2027", "place": "Online", "opening": "2027-03-01 08:00:00"}]}


HOSTILE = [_hostile("conf/../../evil"), _hostile("AI\\..\\..\\evil2", "Evil Two"),
           _hostile("AI/..", "!!!"), _hostile("AI/con", "CON"), _hostile("C:x", "C:")]


def test_ids_from_ccfddl_are_normalised_or_skipped(vdata):
    data = vdata(conf=ccfddl_conf() + HOSTILE)
    assert all(SAFE.match(k) for k in data.by_key)
    assert {"evil", "evil2", "c-x"} <= set(data.by_key)         # what is left after normalising
    assert data.skipped == 2                                     # "AI/.." with title "!!!", and "con"
    assert any("2 ccfddl series were skipped" in w for w in data.warnings)
    for k in ("evil", "evil2"):
        assert venues.source_url(data.by_key[k]) == venues.CONF_URL   # no URL built from a hostile key
    assert venues.source_url(data.by_key["iclr"]).endswith("/conference/AI/iclr.yml")


def test_a_hostile_series_never_writes_outside_venues(cli, venue_env, data_dir):
    venue_env.add(venues.CONF_URL, body=json.dumps(ccfddl_conf() + HOSTILE),
                  headers={"Content-Type": "application/json"})
    root = (data_dir / "venues").resolve()
    for key in ("evil", "evil2"):
        code, out = cli("venue", "brief", key, "--year", "2026")
        assert code == 0
        from pathlib import Path
        assert Path(out["data"]["path"]).resolve().is_relative_to(root)
        code, out = cli("venue", "watch", "add", key, "--year", "2026")
        assert code == 0 and out["data"]["venue"]["key"] == key
    assert any("skipped" in w for w in cli("venue", "refresh", "--force")[1]["warnings"])
    outside = [p for p in data_dir.parent.rglob("*") if p.is_file() and not p.resolve().is_relative_to(data_dir.resolve())
               and "app-home" not in p.parts]
    assert outside == []


@pytest.mark.parametrize("argv", [
    ["../x", "--year", "2026"], ["..\\x", "--year", "2026"], ["C:x", "--year", "2026"], ["a/b", "--year", "2026"],
    ["iclr", "--year", "2026", "--track", "a/b"], ["iclr", "--year", "2026", "--track", ".."],
    ["iclr", "--year", "2026", "--track", "..\\..\\x"], ["iclr", "--year", "1800"], ["iclr", "--year", "30000"],
])
def test_a_key_track_or_year_that_could_escape_is_a_usage_error(cli, venue_env, data_dir, argv):
    code, out = cli("venue", "brief", *argv)
    assert code == 2 and out["error"]["code"] == "USAGE" and out["error"]["fix"]


@pytest.mark.parametrize("key, year, track", [
    ("../../x", 2026, ""), ("..\\x", 2026, ""), ("C:x", 2026, ""), ("a/b", 2026, ""), ("iclr", "2026", ""),
    ("iclr", 1899, ""), ("iclr", True, ""), ("iclr", 2026, "a/b"), ("iclr", 2026, "../x"), ("nul", 2026, ""),
])
def test_brief_path_checks_every_part(vpaths, key, year, track):
    with pytest.raises(UsageError):
        venues.brief_path(vpaths, key, year, track)


def test_brief_path_refuses_a_path_that_resolves_outside_venues(vpaths, monkeypatch):
    """Belt and braces: even if a bad key got past the check, the resolved path is refused."""
    monkeypatch.setattr(venues, "check_key", lambda text: text)
    with pytest.raises(UsageError, match="leave the venues folder"):
        venues.brief_path(vpaths, "../../outside", 2026)
    assert venues.brief_path(vpaths, "iclr", 2026).resolve().is_relative_to(vpaths.venues.resolve())


def test_watch_years_are_checked(vpaths, vdata):
    with pytest.raises(UsageError):
        venues.watch_add(vpaths, vdata(), "iclr", 20270, TODAY)
    with pytest.raises(UsageError):
        venues.watch_set(vpaths, vdata(), "iclr", 1800, ["paper=2027-01-01"], "https://iclr.cc/", TODAY)
    assert not vpaths.watch_list.exists()
