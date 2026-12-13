"""Doctor's checks of the data folder's records (workstream J).

The machine is faked through `Probes`; the data folder is a real temp folder with
real files, written the way the commands write them.
"""
import io
import json
import os
import stat
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from brutal_scholar import doctor
from brutal_scholar.doctor import Probes

GB = 1024 ** 3
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc)
PLANTED = "PLANTEDSEED zebra-collar telemetry with quantum gravimeters"


def probes(data: Path, **over) -> Probes:
    base = dict(
        platform="linux", python_version=lambda: (3, 12, 8), import_version=lambda m, d: "1.0",
        which=lambda name: f"/tools/{name}", environ_names=lambda: ["PATH", "CLAUDECODE"],
        package_version=lambda: "0.1.0", installed_version=lambda: "0.1.0", data_dir=lambda cli: data,
        is_writable=lambda folder: True, git_root_above=lambda folder: None, plugin_dir=lambda folder: None,
        disk_free=lambda folder: 50 * GB, long_paths=lambda: True,
        model_info=lambda: {"path": "models", "bytes": 67_000_000},
        index_state=lambda paths: {"state": "fresh", "detail": "ok."}, now=lambda: NOW,
    )
    base.update(over)
    return Probes(**base)


def checks(data: Path, **over) -> tuple[dict, dict]:
    result = doctor.run_checks(probes(data, **over))
    return result, {c["id"]: c for c in result["checks"]}


@pytest.fixture
def data(cli, data_dir):
    """A data folder made by `config init`, as setup leaves it."""
    code, out = cli("config", "init")
    assert code == 0, out
    return data_dir


def write_json(path: Path, value) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def set_config(data: Path, **values) -> None:
    cfg = json.loads((data / "config.json").read_text(encoding="utf-8"))
    cfg.update(values)
    write_json(data / "config.json", cfg)


def watch(data: Path, *entries) -> None:
    write_json(data / "venues" / "watch.json", {"schema": 1, "venues": list(entries)})


# -- an empty data folder (Review Focus 1) -----------------------------------------------------------

def test_doctor_on_an_empty_data_folder(data):
    result, c = checks(data)
    for name in ("config", "personas", "watch-list", "venue-cache", "deadlines", "drop-folder", "inbox",
                 "idea-queue", "board", "outbound-log"):
        assert c[name]["status"] == "pass", (name, c[name])
    assert result["status"] == "pass"
    assert "0 of 3 full idea run(s)" in c["idea-queue"]["detail"]
    assert "Nothing to show" in c["board"]["detail"]


def test_the_command_on_an_empty_data_folder_never_fails_a_record_check(cli, data):
    code, out = cli("doctor")
    assert code == 0 and out["ok"] is True
    ids = {c["id"]: c for c in out["data"]["checks"]}
    for name in ("config", "personas", "watch-list", "deadlines", "inbox", "idea-queue", "board", "outbound-log"):
        assert ids[name]["status"] != "fail", ids[name]
    assert {n["id"] for n in out["data"]["notes"]} >= {"connectors"}


# -- config -----------------------------------------------------------------------------------------

def test_a_missing_config_warns_and_a_broken_one_fails(data):
    (data / "config.json").unlink()
    _, c = checks(data)
    assert c["config"]["status"] == "warn" and "/brutal-scholar:setup" in c["config"]["fix"]
    (data / "config.json").write_text("{not json", encoding="utf-8")
    result, c = checks(data)
    assert c["config"]["status"] == "fail" and c["config"]["fix"]
    assert c["idea-queue"]["status"] == "pass", "the other checks go on with the defaults"
    assert result["status"] == "fail"


# -- personas ---------------------------------------------------------------------------------------

def test_the_real_persona_files_pass(data):
    state = doctor._persona_state(None, None)
    assert state["builtins"] == 9 and not state["invalid"] and state["folder"].endswith("/agents")
    _, c = checks(data, personas=doctor._persona_state)
    assert c["personas"]["status"] == "pass" and "9 built-in personas" in c["personas"]["detail"]


def test_a_missing_or_broken_agent_file_fails(data, tmp_path, monkeypatch):
    from brutal_scholar import personas
    real = personas._plugin_agents()
    agents = tmp_path / "plugin" / "agents"
    agents.mkdir(parents=True)
    for name in personas.ROSTER[1:]:
        (agents / f"{name}.md").write_bytes((real / f"{name}.md").read_bytes())
    (agents / "empiricist.md").write_text("---\nname: empiricist\n---\nno panels line\n", encoding="utf-8")
    monkeypatch.setattr(personas, "agent_folders", lambda: [("plugin", agents)])
    _, c = checks(data, personas=doctor._persona_state)
    p = c["personas"]
    assert p["status"] == "fail"
    assert f"agents/{personas.ROSTER[0]}.md is missing" in p["detail"] and "empiricist.md" in p["detail"]
    assert "claude plugin update" in p["fix"]


def test_a_custom_persona_that_does_not_parse_warns(data):
    (data / "personas").mkdir()
    (data / "personas" / "my-advisor.md").write_text("not a persona", encoding="utf-8")
    _, c = checks(data, personas=doctor._persona_state)
    assert c["personas"]["status"] == "warn" and "my-advisor.md" in c["personas"]["detail"]
    assert "persona list" in c["personas"]["fix"]


# -- venues -----------------------------------------------------------------------------------------

def test_a_broken_watch_list_fails_and_the_rest_goes_on(data):
    (data / "venues").mkdir()
    (data / "venues" / "watch.json").write_text("[oops", encoding="utf-8")
    _, c = checks(data)
    assert c["watch-list"]["status"] == "fail" and "watch.json" in c["watch-list"]["fix"]
    assert c["deadlines"]["status"] == "warn" and c["board"]["status"] in ("pass", "warn")


def test_a_date_within_a_week_warns_and_within_two_weeks_is_listed(data):
    soon = (NOW.date() + timedelta(days=5)).isoformat()
    later = (NOW.date() + timedelta(days=12)).isoformat()
    watch(data, {"key": "acl", "year": 2027, "dates": {"paper": later, "abstract": soon}, "sources": {}})
    _, c = checks(data)
    d = c["deadlines"]
    assert d["status"] == "warn" and "acl 2027 abstract" in d["detail"] and "2 watched date(s)" in d["detail"]
    assert "venue watch check" in d["fix"]
    watch(data, {"key": "acl", "year": 2027, "dates": {"paper": later}, "sources": {}})
    assert checks(data)[1]["deadlines"]["status"] == "pass"


def test_the_ccfddl_cache_age(data):
    watch(data, {"key": "icml", "year": 2027, "dates": {}, "sources": {}})
    c = checks(data)[1]["venue-cache"]
    assert c["status"] == "warn" and "venue refresh" in c["fix"], "watched venues and no cache"
    meta = data / ".cache" / "ccfddl" / "meta.json"
    write_json(meta, {"fetched_epoch": (NOW - timedelta(days=2)).timestamp()})
    assert checks(data)[1]["venue-cache"]["status"] == "pass"
    write_json(meta, {"fetched_epoch": (NOW - timedelta(days=20)).timestamp()})
    c = checks(data)[1]["venue-cache"]
    assert c["status"] == "warn" and "20 day(s) ago" in c["detail"] and "venue refresh" in c["fix"]
    set_config(data, offline=True)
    assert "offline" in checks(data)[1]["venue-cache"]["detail"]
    meta.write_text("{broken", encoding="utf-8")
    assert checks(data)[1]["venue-cache"]["status"] == "warn"


# -- ideas: the drop folder, the inbox and the queue ---------------------------------------------

def test_a_missing_drop_folder_warns(data, tmp_path):
    set_config(data, drop_folder=str(tmp_path / "iCloudDrive" / "ideas"), capture_channel="shortcut")
    c = checks(data)[1]["drop-folder"]
    assert c["status"] == "warn" and "sync app" in c["detail"] and "config set drop_folder" in c["fix"]
    (tmp_path / "iCloudDrive" / "ideas").mkdir(parents=True)
    assert checks(data)[1]["drop-folder"]["status"] == "pass"


def test_seeds_waiting_long_warn_and_point_at_the_idea_runner(cli, data, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(PLANTED.encode()), encoding="utf-8"))
    assert cli("idea", "capture", "-", "--via", "chat")[0] == 0
    _, c = checks(data, now=lambda: datetime.now(timezone.utc))
    assert c["inbox"]["status"] == "pass" and "1 seed(s)" in c["inbox"]["detail"]
    _, c = checks(data, now=lambda: datetime.now(timezone.utc) + timedelta(days=5))
    assert c["inbox"]["status"] == "warn" and "brutal-scholar:idea-runner" in c["inbox"]["fix"]
    assert "1 item(s) wait (1 would start a new run)" in c["idea-queue"]["detail"]


def test_a_zero_budget_with_seeds_waiting_warns(cli, data, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(PLANTED.encode()), encoding="utf-8"))
    assert cli("idea", "capture", "-", "--via", "chat")[0] == 0
    set_config(data, idea_daily_runs=0)
    c = checks(data, now=lambda: datetime.now(timezone.utc))[1]["idea-queue"]
    assert c["status"] == "warn" and "idea_daily_runs" in c["fix"]


def test_doctor_never_shows_a_seed_or_an_idea(cli, data, monkeypatch):
    for text in (PLANTED, PLANTED + " second"):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8"))
        assert cli("idea", "capture", "-", "--via", "chat")[0] == 0
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(PLANTED.encode()), encoding="utf-8"))
    assert cli("idea", "intake", "--text", "-")[0] == 0
    code, out = cli("doctor")
    text = json.dumps(out)
    assert code == 0 and "PLANTEDSEED" not in text and "gravimeters" not in text
    ids = {c["id"]: c for c in out["data"]["checks"]}
    assert "2 seed(s)" in ids["inbox"]["detail"] and "3 item(s) wait" in ids["idea-queue"]["detail"]


def test_a_check_that_raises_is_a_warning_not_a_crash(data, monkeypatch):
    from brutal_scholar import ideas

    def broken(*a, **k):
        raise ImportError("yaml is broken")
    monkeypatch.setattr(ideas, "queue", broken)
    result, c = checks(data)
    assert c["idea-queue"]["status"] == "warn" and "yaml is broken" in c["idea-queue"]["detail"]
    assert c["idea-queue"]["fix"] and c["board"]["status"] == "pass"


# -- the board --------------------------------------------------------------------------------------

def test_the_board_never_built_stale_and_fresh(cli, data):
    assert cli("project", "new", "alpha", "--title", "Alpha")[0] == 0
    c = checks(data)[1]["board"]
    assert c["status"] == "warn" and "never been built" in c["detail"] and "board build" in c["fix"]
    assert cli("board", "build")[0] == 0
    assert checks(data)[1]["board"]["status"] == "pass"
    record = data / "projects" / "alpha" / "project.md"
    later = time.time() + 120
    os.utime(record, (later, later))
    c = checks(data)[1]["board"]
    assert c["status"] == "warn" and "before the latest change" in c["detail"]


# -- the logs ---------------------------------------------------------------------------------------

def test_a_read_only_outbound_log_fails(data):
    log = data / "logs" / "outbound.jsonl"
    log.write_text('{"host": "api.openalex.org"}\n', encoding="utf-8")
    assert checks(data, can_append=doctor._can_append)[1]["outbound-log"]["status"] == "pass"
    os.chmod(log, stat.S_IREAD)
    try:
        c = checks(data, can_append=doctor._can_append)[1]["outbound-log"]
        assert c["status"] == "fail" and "outbound.jsonl" in c["detail"] and c["fix"]
    finally:
        os.chmod(log, stat.S_IREAD | stat.S_IWRITE)
    assert log.read_text(encoding="utf-8") == '{"host": "api.openalex.org"}\n', "the probe writes nothing"


def test_an_unwritable_logs_folder_fails(data):
    c = checks(data, is_writable=lambda folder: folder.name != "logs")[1]["outbound-log"]
    assert c["status"] == "fail" and c["fix"]


# -- notes, harness and redaction -------------------------------------------------------------------

def test_connectors_are_a_note_never_a_check(data):
    result, c = checks(data)
    assert "connectors" not in c
    note = {n["id"]: n["detail"] for n in result["notes"]}
    assert "/mcp" in note["connectors"] and "Gmail" in note["connectors"] and "Calendar" in note["connectors"]
    assert "ANTHROPIC_API_KEY" in note["sign-in"]
    lite, _ = checks(data, environ_names=lambda: ["CURSOR_TRACE_ID"])
    assert "Claude Code" in lite["notes"][0]["detail"]


@pytest.mark.parametrize("home,value,expected", [
    ("C:\\Users\\jane", "C:/Users/jane/brutal-scholar-data", "~/brutal-scholar-data"),
    ("C:\\Users\\jane", "The data folder is C:\\Users\\jane\\data.", "The data folder is ~\\data."),
    ("C:\\Users\\jane", "c:/users/JANE/x", "~/x"),
    ("C:\\Users\\jane", "C:/Users/janet/x", "C:/Users/janet/x"),
    ("/home/jane", "at /home/jane/.local/bin/uv", "at ~/.local/bin/uv"),
    ("/home/jane", "/home/jane", "~"),
    ("/home/jane", "/home/janet/x", "/home/janet/x"),
])
def test_redact_home(home, value, expected):
    assert doctor.redact_home({"a": [value]}, home=home) == {"a": [expected]}


def test_doctor_redact_writes_the_home_folder_as_a_tilde(cli, data, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    code, out = cli("doctor", "--redact")
    assert code == 0 and out["data"]["redacted"] is True
    assert out["data"]["data_dir"] == "~/data"

    def strings(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for k, x in v.items():
                yield k
                yield from strings(x)
        elif isinstance(v, list):
            for x in v:
                yield from strings(x)
    seen = list(strings(out["data"]))
    assert any(s.startswith("~") or "~/" in s for s in seen)
    for form in (str(tmp_path), str(tmp_path).replace("\\", "/")):
        assert not any(form.casefold() in s.casefold() for s in seen), form
