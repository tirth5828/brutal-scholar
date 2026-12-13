"""ccfddl's data: the 7-day cache, find and show, sourced acceptance rates."""
import json
import time
from datetime import date

import pytest

from brutal_scholar import venues

CONF, ACC = venues.CONF_URL, venues.ACC_URL


def test_refresh_fetches_both_files_once_then_serves_the_cache(cli, venue_env):
    code, out = cli("venue", "refresh")
    assert code == 0 and out["ok"]
    data = out["data"]
    assert data["origin"] == "network" and data["series"] == 12 and data["series_with_acceptance_rates"] == 12
    assert data["licence"].startswith("MIT")
    assert [r["url"] for r in venue_env.requests] == [CONF, ACC]
    code, out = cli("venue", "refresh")
    assert out["data"]["origin"] == "cache"
    assert len(venue_env.requests) == 2                 # nothing sent: the copy is under 7 days old


def test_force_fetches_again(cli, venue_env):
    cli("venue", "refresh")
    code, out = cli("venue", "refresh", "--force")
    assert code == 0 and out["data"]["origin"] == "network"
    assert len(venue_env.requests) == 4


def test_a_copy_older_than_seven_days_is_fetched_again(cli, venue_env, vpaths):
    cli("venue", "refresh")
    meta = vpaths.venue_cache / "meta.json"
    m = json.loads(meta.read_text(encoding="utf-8"))
    m["fetched_epoch"] = time.time() - 8 * 86400
    meta.write_text(json.dumps(m), encoding="utf-8")
    code, out = cli("venue", "find", "iclr")
    assert code == 0 and out["data"]["venue_data"]["origin"] == "network"
    assert len(venue_env.requests) == 4


def test_ccfddl_down_falls_back_to_the_old_copy_with_a_warning(cli, venue_env, vpaths, monkeypatch):
    from venuekit import DownTransport
    cli("venue", "refresh")
    meta = vpaths.venue_cache / "meta.json"
    m = json.loads(meta.read_text(encoding="utf-8"))
    m["fetched_epoch"] = time.time() - 30 * 86400
    meta.write_text(json.dumps(m), encoding="utf-8")
    down = DownTransport()
    monkeypatch.setattr(venues, "make_transport", lambda paths, config: down)
    code, out = cli("venue", "show", "iclr")
    assert code == 0 and out["data"]["key"] == "iclr"
    assert any("could not be reached" in w and "30 days old" in w for w in out["warnings"])
    assert down.requests == [CONF]


class _Answer:
    def __init__(self, url, body):
        import email.message
        self.status, self._url, self._body = 200, url, body
        self.headers = email.message.Message()
        self.headers["Content-Type"] = "application/json"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._body


class _Opener:
    def __init__(self):
        from venuekit import ACC_FIXTURE, CONF_FIXTURE
        self.bodies = {CONF: json.loads(CONF_FIXTURE.read_text(encoding="utf-8"))["body"].encode("utf-8"),
                       ACC: json.loads(ACC_FIXTURE.read_text(encoding="utf-8"))["body"].encode("utf-8")}
        self.urls = []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        return _Answer(request.full_url, self.bodies[request.full_url])


def test_force_goes_past_the_http_layers_own_cache(vpaths):
    """Through the real HttpTransport: a stale copy is served from the HTTP layer's one-day cache,
    while `--force` asks for a fresh answer (max_age=0)."""
    from brutal_scholar.config import Config
    from brutal_scholar.http import HttpTransport
    opener = _Opener()
    transport = HttpTransport(vpaths, config=Config(), opener=opener, sleep=lambda s: None)
    data = venues.load(vpaths, lambda: transport)
    assert data.origin == "network" and opener.urls == [CONF, ACC]
    meta = vpaths.venue_cache / "meta.json"
    m = json.loads(meta.read_text(encoding="utf-8"))
    m["fetched_epoch"] = time.time() - 8 * 86400
    meta.write_text(json.dumps(m), encoding="utf-8")
    venues.load(vpaths, lambda: transport)
    assert len(opener.urls) == 2                      # the HTTP cache answered
    venues.load(vpaths, lambda: transport, force=True)
    assert opener.urls == [CONF, ACC, CONF, ACC]
    logged = [json.loads(line)["url"] for line in vpaths.outbound_log.read_text(encoding="utf-8").splitlines()]
    assert logged == [CONF, ACC, CONF, ACC]           # every request that left is in the outbound log


def test_find_matches_titles_descriptions_and_ids(cli, venue_env):
    code, out = cli("venue", "find", "neurips")
    assert code == 0
    first = out["data"]["matches"][0]
    assert first["key"] == "nips" and first["title"] == "NeurIPS"
    assert {"key", "title", "sub", "ccf", "core", "thcpl", "dblp"} <= set(first)
    _, out = cli("venue", "find", "data mining")
    assert [m["key"] for m in out["data"]["matches"]] == ["sigkdd"]
    _, out = cli("venue", "find", "learning representations")
    assert out["data"]["matches"][0]["key"] == "iclr"
    _, out = cli("venue", "find", "kdd")
    assert out["data"]["matches"][0]["key"] == "sigkdd"
    _, out = cli("venue", "find", "no such venue anywhere")
    assert out["data"]["matches"] == [] and out["data"]["total"] == 0


def test_show_takes_a_title_or_a_dblp_key_and_reports_the_canonical_key(cli, venue_env):
    code, out = cli("venue", "show", "neurips", "--year", "2026")
    assert code == 0
    d = out["data"]
    assert d["key"] == "nips" and d["dblp_stream"] == "conf/nips"
    ed = d["edition"]
    assert ed["year"] == 2026 and ed["timezone"] == "UTC+0"
    assert (ed["conference_start"], ed["conference_end"]) == ("2026-12-08", "2026-12-11")
    assert ed["rounds"][0]["paper"] == "2026-05-07 11:59:59"
    assert d["brief"]["path"].endswith("venues/nips/2026/brief.md")
    _, out = cli("venue", "show", "kdd")
    assert out["data"]["key"] == "sigkdd" and out["data"]["dblp_stream"] == "conf/kdd"


def test_acceptance_rates_always_carry_counts_and_their_source(cli, venue_env):
    _, out = cli("venue", "show", "iclr")
    rates = out["data"]["acceptance"]
    assert [r["year"] for r in rates] == sorted(r["year"] for r in rates)
    r2026 = next(r for r in rates if r["year"] == 2026)
    assert (r2026["submitted"], r2026["accepted"], r2026["rate_percent"]) == (19525, 5355, 27.4)
    assert r2026["source"].startswith("https://blog.iclr.cc/")
    assert r2026["source_type"] == "venue-or-publisher"
    for r in rates:
        assert r["source"] and isinstance(r["submitted"], int) and isinstance(r["accepted"], int)
    text = json.dumps(out["data"]).lower()
    assert "odds" not in text.replace("never read a rate as anyone's odds", "")
    _, out = cli("venue", "show", "aaai")
    r2025 = next(r for r in out["data"]["acceptance"] if r["year"] == 2025)
    assert r2025["source_type"] == "secondary"           # csconfstats is an aggregator


def test_show_without_a_year_picks_the_edition_still_to_come(cli, venue_env):
    _, out = cli("venue", "show", "icml")
    d = out["data"]
    assert d["edition"]["year"] == 2027
    assert d["next_deadline"] == {"year": 2027, "name": "abstract", "date": "2027-01-14", "days_left": 32,
                                  "timezone": "AoE", "link": "https://icml.cc/Conferences/2027",
                                  "abstract": "2027-01-14", "paper": "2027-01-22"}
    assert d["edition"]["turnaround"]["days"] == 101
    _, out = cli("venue", "show", "iclr")
    assert out["data"]["edition"]["year"] == 2027 and out["data"]["next_deadline"] is None


def test_show_a_year_ccfddl_lacks_warns_and_lists_the_years(cli, venue_env):
    code, out = cli("venue", "show", "iclr", "--year", "2031")
    assert code == 0 and out["data"]["edition"] is None
    assert 2027 in out["data"]["years"]
    assert any("no 2031 edition" in w for w in out["warnings"])


def test_an_id_two_venues_share_names_both(cli, venue_env):
    code, out = cli("venue", "show", "sec")
    assert code == 2 and out["error"]["code"] == "USAGE"
    assert "sec-ds" in out["error"]["fix"] and "sec-sc" in out["error"]["fix"]
    code, out = cli("venue", "show", "sec-sc")
    assert code == 0 and out["data"]["title"] == "SEC" and out["data"]["dblp"] == "sec"


def test_an_unknown_venue_is_not_found_with_a_way_forward(cli, venue_env):
    code, out = cli("venue", "show", "zzconf")
    assert code == 1 and out["error"]["code"] == "NOT_FOUND"
    assert "venue find" in out["error"]["fix"] and "watch set" in out["error"]["fix"]


@pytest.mark.parametrize("text, opening, start, end", [
    ("April 26-28, 2027", None, date(2027, 4, 26), date(2027, 4, 28)),
    ("December 8-10 (Sydney), December 9-11 (Atlanta and Paris), 2026", None, date(2026, 12, 8), date(2026, 12, 11)),
    ("May 10 - 14, 2027", None, date(2027, 5, 10), date(2027, 5, 14)),
    ("June 09 - 11, 2026", None, date(2026, 6, 9), date(2026, 6, 11)),
    ("July 29 - August 2, 2027", None, date(2027, 7, 29), date(2027, 8, 2)),
    ("December 30, 2026 - January 3, 2027", None, date(2026, 12, 30), date(2027, 1, 3)),
    ("Oct 13-16, 2026", None, date(2026, 10, 13), date(2026, 10, 16)),
    ("TBD", "2027-03-01 08:00:00", date(2027, 3, 1), None),
    ("", None, None, None),
])
def test_conference_days_are_read_from_ccfddls_free_text(text, opening, start, end):
    assert venues.conference_days(text, opening) == (start, end)


def test_a_tbd_deadline_is_never_turned_into_a_date():
    conf = {"year": 2027, "timeline": [{"abstract_deadline": "2026-05-01 23:59:59", "deadline": "TBD"}],
            "date": "June 1-3, 2027"}
    assert venues.edition_dates(conf) == {"abstract": "2026-05-01", "conference_start": "2027-06-01",
                                          "conference_end": "2027-06-03"}
    assert venues._round(conf["timeline"][0])["paper"] == "TBD"
