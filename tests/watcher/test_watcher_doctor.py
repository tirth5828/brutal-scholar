"""doctor's watcher check: when the last pass ran and what it found. It never fails a run."""
import json

from brutal_scholar import doctor
from brutal_scholar.doctor import Probes


def _check(data_dir):
    p = Probes(platform="linux", python_version=lambda: (3, 12, 8), import_version=lambda m, d: "1.0",
               which=lambda name: f"/tools/{name}", environ_names=lambda: ["PATH"], package_version=lambda: "0.1.0",
               installed_version=lambda: "0.1.0", data_dir=lambda cli: data_dir, is_writable=lambda folder: True,
               git_root_above=lambda folder: None, plugin_dir=lambda folder: None, disk_free=lambda folder: 10 ** 12,
               long_paths=lambda: True, model_info=lambda: {"path": "m", "bytes": 1},
               index_state=lambda paths: {"state": "fresh", "detail": "ok."})
    return {c["id"]: c for c in doctor.run_checks(p)["checks"]}["watcher"]


def test_no_pass_yet_is_a_pass(cli, data_dir):
    cli("config", "init")
    c = _check(data_dir)
    assert c["status"] == "pass" and "has not run" in c["detail"] and "library-watch" in c["detail"]


def test_the_last_pass_is_shown(cli, data_dir):
    cli("config", "init")
    assert cli("watcher", "run")[0] == 0
    c = _check(data_dir)
    assert c["status"] == "pass" and "last watcher pass" in c["detail"]


def test_a_failed_pass_warns_with_its_fix(cli, data_dir):
    cli("config", "init")
    state = data_dir / "state" / "watcher.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"schema": 1, "passes": 1, "last_pass": {
        "outcome": "error", "finished": "2026-12-13T09:00:00+00:00",
        "ingest": {"status": "error", "code": "BAD_RULES", "message": "rules.json does not parse.",
                   "fix": "Fix or delete state/rules.json."}}}), encoding="utf-8")
    c = _check(data_dir)
    assert c["status"] == "warn" and "rules.json does not parse" in c["detail"] and "rules.json" in c["fix"]


def test_a_damaged_state_file_is_not_a_crash(cli, data_dir):
    cli("config", "init")
    state = data_dir / "state" / "watcher.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("[1, 2", encoding="utf-8")
    assert _check(data_dir)["status"] == "pass"
