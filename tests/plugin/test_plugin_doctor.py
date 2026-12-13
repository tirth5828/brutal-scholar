"""Doctor: each check with a faked probe, and the rules it must never break.

Every look at the machine is a field of `Probes`, so these tests replace the
look and never depend on this machine's real home folder, PATH or registry.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from brutal_scholar import __version__, doctor
from brutal_scholar.doctor import Probes

GB = 1024 ** 3
SRC = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "python" / "src"


def healthy(tmp_path, **over) -> Probes:
    """Probes for a machine where everything is in place."""
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    if not (data / "config.json").exists():
        (data / "config.json").write_text('{"schema": 1}', encoding="utf-8")     # what `config init` leaves
    base = dict(
        personas=lambda paths, cfg: {"origin": "plugin", "folder": "agents", "builtins": 9, "custom": 0,
                                     "invalid": [], "problems": []},
        platform="win32",
        python_version=lambda: (3, 12, 8),
        import_version=lambda module, dist: "1.2.3",
        which=lambda name: f"/tools/{name}",
        environ_names=lambda: ["HOME", "PATH"],
        package_version=lambda: "0.1.0",
        installed_version=lambda: "0.1.0",
        data_dir=lambda cli: data,
        is_writable=lambda folder: True,
        git_root_above=lambda folder: None,
        plugin_dir=lambda folder: None,
        disk_free=lambda folder: 50 * GB,
        long_paths=lambda: True,
        model_info=lambda: {"path": "models", "bytes": 67_000_000},
        index_state=lambda paths: {"state": "fresh", "detail": "3 entries, 9 rows."},
    )
    base.update(over)
    return Probes(**base)


def by_id(result) -> dict:
    return {c["id"]: c for c in result["checks"]}


def run(tmp_path, **over):
    result = doctor.run_checks(healthy(tmp_path, **over))
    return result, by_id(result)


# -- the shape ---------------------------------------------------------------------------------

def test_a_healthy_machine_passes_everything(tmp_path):
    result, checks = run(tmp_path)
    assert result["status"] == "pass"
    assert result["summary"] == {"pass": len(result["checks"]), "warn": 0, "fail": 0}
    assert result["data_dir"].endswith("/data")
    for c in result["checks"]:
        assert set(c) == {"id", "status", "detail", "fix"}
        assert c["status"] == "pass" and c["detail"] and c["fix"] == ""
    for expected in ("python", "lib-pypdf", "lib-lancedb", "lib-fastembed", "lib-numpy", "lib-pyyaml",
                     "lib-beautifulsoup4", "lib-rapidfuzz", "uv", "git", "command", "installed-version",
                     "data-folder", "data-folder-writable", "data-folder-synced", "data-folder-in-repo",
                     "disk-space", "long-paths", "embedding-model", "index", "key-variables",
                     "anthropic-api-key", "harness",
                     # the data folder's records (workstream J)
                     "config", "personas", "watch-list", "venue-cache", "deadlines", "drop-folder", "inbox",
                     "idea-queue", "board", "outbound-log"):
        assert expected in checks
    assert len(checks) == len(result["checks"]), "check ids are unique"
    json.dumps(result)


def test_overall_status_is_the_worst_check(tmp_path):
    assert run(tmp_path, long_paths=lambda: False)[0]["status"] == "warn"
    result, _ = run(tmp_path, long_paths=lambda: False, python_version=lambda: (3, 11, 9))
    assert result["status"] == "fail" and result["summary"]["warn"] == 1 and result["summary"]["fail"] == 1


def test_every_failing_or_warning_check_carries_a_fix(tmp_path):
    result, _ = run(tmp_path, python_version=lambda: (3, 13, 0), which=lambda name: None,
                    installed_version=lambda: None, is_writable=lambda folder: False,
                    disk_free=lambda folder: 1 * GB, long_paths=lambda: None, model_info=lambda: None,
                    index_state=lambda paths: {"state": "missing", "detail": ""},
                    environ_names=lambda: ["ANTHROPIC_API_KEY"])
    bad = [c for c in result["checks"] if c["status"] != "pass"]
    assert len(bad) >= 10
    assert all(c["fix"] for c in bad)


# -- python and libraries ----------------------------------------------------------------------

@pytest.mark.parametrize("version,status", [((3, 12, 0), "pass"), ((3, 12, 9), "pass"),
                                            ((3, 11, 9), "fail"), ((3, 13, 1), "fail")])
def test_python_must_be_3_12(tmp_path, version, status):
    _, checks = run(tmp_path, python_version=lambda: version)
    assert checks["python"]["status"] == status
    if status == "fail":
        assert "uv tool install --python 3.12" in checks["python"]["fix"]


def test_a_broken_library_is_reported_not_crashed_on(tmp_path):
    def importer(module, dist):
        if module == "lancedb":
            raise ImportError("DLL load failed while importing lance")
        return "9.9"
    result, checks = run(tmp_path, import_version=importer)
    assert checks["lib-lancedb"]["status"] == "fail"
    assert "DLL load failed" in checks["lib-lancedb"]["detail"] and checks["lib-lancedb"]["fix"]
    assert checks["lib-pypdf"]["status"] == "pass" and "9.9" in checks["lib-pypdf"]["detail"]
    assert result["status"] == "fail"


def test_a_library_that_raises_something_odd_is_still_reported(tmp_path):
    def importer(module, dist):
        raise RuntimeError("numpy.dtype size changed")
    _, checks = run(tmp_path, import_version=importer)
    assert all(checks[f"lib-{dist}"]["status"] == "fail" for _, dist in doctor.CORE_LIBRARIES)


def test_the_real_import_probe_reports_a_version_and_raises_on_a_missing_module():
    assert doctor._import_version("json", "no-such-distribution-xyz")      # falls back, never crashes
    assert doctor._import_version("numpy", "numpy")[0].isdigit()
    with pytest.raises(ImportError):
        doctor._import_version("no_such_module_xyz", "no-such-module-xyz")


# -- tools and the command ---------------------------------------------------------------------

def test_missing_uv_and_git_warn(tmp_path):
    _, checks = run(tmp_path, which=lambda name: None if name in ("uv", "git") else "/tools/x")
    assert checks["uv"]["status"] == "warn" and "docs.astral.sh/uv" in checks["uv"]["fix"]
    assert checks["git"]["status"] == "warn" and checks["git"]["fix"]
    assert checks["command"]["status"] == "pass"


def test_command_not_on_path_fails(tmp_path):
    _, checks = run(tmp_path, which=lambda name: None if name == "brutal-scholar" else "/tools/x")
    assert checks["command"]["status"] == "fail" and "/brutal-scholar:setup" in checks["command"]["fix"]
    assert "uvx" not in json.dumps(checks)


@pytest.mark.parametrize("marked", [None, "0.0.9"])
def test_installed_version_missing_or_different_warns_with_the_reinstall_line(tmp_path, marked):
    _, checks = run(tmp_path, installed_version=lambda: marked)
    c = checks["installed-version"]
    assert c["status"] == "warn"
    assert "/brutal-scholar:setup" in c["fix"]
    assert "`uv tool install --python 3.12 --force -c constraints.txt .`" in c["fix"]
    assert "change into the folder `<plugin root>/python` first" in c["fix"]


def test_the_reinstall_line_never_passes_a_path_to_uv():
    """uv splits a path at a space, so the line installs `.` from inside the package folder."""
    assert doctor.REINSTALL == "uv tool install --python 3.12 --force -c constraints.txt ."
    assert '"' not in doctor.REINSTALL and "/" not in doctor.REINSTALL and "\\" not in doctor.REINSTALL
    assert doctor.REINSTALL in doctor.REINSTALL_FIX and doctor.REINSTALL_FOLDER in doctor.REINSTALL_FIX
    assert "uvx" not in doctor.REINSTALL_FIX and "pip" not in doctor.REINSTALL_FIX


def test_the_real_installed_version_probe_reads_the_app_home():
    from brutal_scholar.paths import installed_version_file
    assert doctor._installed_version() is None
    installed_version_file().parent.mkdir(parents=True)
    installed_version_file().write_bytes(b"0.4.2\r\n")
    assert doctor._installed_version() == "0.4.2"


# -- the data folder ---------------------------------------------------------------------------

def test_no_data_folder_yet_is_a_warning_that_points_at_setup(tmp_path):
    result, checks = run(tmp_path, data_dir=lambda cli: None)
    assert checks["data-folder"]["status"] == "warn" and "/brutal-scholar:setup" in checks["data-folder"]["fix"]
    assert result["data_dir"] is None
    assert "index" not in checks and "data-folder-writable" not in checks
    assert "disk-space" in checks


def test_a_data_folder_that_is_gone_fails(tmp_path):
    _, checks = run(tmp_path, data_dir=lambda cli: tmp_path / "moved-away")
    assert checks["data-folder"]["status"] == "fail" and "/brutal-scholar:setup" in checks["data-folder"]["fix"]


def test_the_real_data_dir_probe_follows_the_pointer_and_the_flag(tmp_path):
    from brutal_scholar.paths import write_pointer
    assert doctor._data_dir(None) is None
    write_pointer(tmp_path / "data")
    assert doctor._data_dir(None) == Path(str((tmp_path / "data").resolve()).replace("\\", "/"))
    assert doctor._data_dir(str(tmp_path / "other")) == (tmp_path / "other").resolve()


def test_unwritable_data_folder_fails(tmp_path):
    _, checks = run(tmp_path, is_writable=lambda folder: False)
    assert checks["data-folder-writable"]["status"] == "fail"


def test_the_real_writable_probe(tmp_path):
    assert doctor._is_writable(tmp_path) is True
    assert doctor._is_writable(tmp_path / "missing") is False
    assert list(tmp_path.iterdir()) == [], "the probe leaves nothing behind"


@pytest.mark.parametrize("folder,service", [("OneDrive", "OneDrive"), ("OneDrive - Some University", "OneDrive"),
                                            ("Dropbox", "Dropbox"), ("iCloudDrive", "iCloud"),
                                            ("Google Drive", "Google Drive")])
def test_a_synced_data_folder_warns(tmp_path, folder, service):
    synced = tmp_path / folder / "brutal-scholar-data"
    synced.mkdir(parents=True)
    _, checks = run(tmp_path, data_dir=lambda cli: synced)
    c = checks["data-folder-synced"]
    assert c["status"] == "warn" and service in c["detail"] and "lock" in c["detail"] and c["fix"]


def test_synced_folder_names():
    assert doctor.synced_folder_name(Path("C:/Users/x/OneDrive/Documents/data")) == "OneDrive"
    assert doctor.synced_folder_name(Path("/Users/x/Library/Mobile Documents/com~apple~CloudDocs/d")) == "iCloud"
    assert doctor.synced_folder_name(Path("/home/x/brutal-scholar-data")) is None
    assert doctor.synced_folder_name(Path("/home/x/one-drive-notes/data")) is None


def test_a_data_folder_inside_a_git_tree_fails(tmp_path):
    repo = tmp_path / "some-repo"
    inside = repo / "notes" / "data"
    inside.mkdir(parents=True)
    (repo / ".git").mkdir()
    _, checks = run(tmp_path, data_dir=lambda cli: inside, git_root_above=doctor.git_root_above)
    c = checks["data-folder-in-repo"]
    assert c["status"] == "fail" and "some-repo" in c["detail"] and c["fix"]


def test_git_root_above_ignores_the_data_folders_own_repository(tmp_path):
    if doctor.git_root_above(tmp_path) is not None:
        pytest.skip("the temp folder is itself inside a git working tree on this machine")
    data = tmp_path / "data"
    (data / ".git").mkdir(parents=True)
    assert doctor.git_root_above(data) is None
    assert doctor.git_root_above(data / "library") == data
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")     # a worktree's .git is a file
    assert doctor.git_root_above(tmp_path / "wt" / "deep" / "er") == tmp_path / "wt"


def test_a_data_folder_inside_the_plugin_fails(tmp_path):
    plugin = tmp_path / "cache" / "brutal-scholar"
    (plugin / ".claude-plugin").mkdir(parents=True)
    inside = plugin / "data"
    inside.mkdir()
    _, checks = run(tmp_path, data_dir=lambda cli: inside, plugin_dir=doctor.plugin_dir_at_or_above)
    assert checks["data-folder-in-repo"]["status"] == "fail"
    assert "plugin" in checks["data-folder-in-repo"]["detail"]
    assert doctor.plugin_dir_at_or_above(Path("/home/x/.claude/plugins/cache/m/p/1.0/data")) is not None
    assert doctor.plugin_dir_at_or_above(tmp_path / "plain") is None


# -- disk, long paths, model, index ------------------------------------------------------------

def test_low_disk_space_warns_under_2_gb(tmp_path):
    assert run(tmp_path, disk_free=lambda folder: 2 * GB)[1]["disk-space"]["status"] == "pass"
    c = run(tmp_path, disk_free=lambda folder: 2 * GB - 1)[1]["disk-space"]
    assert c["status"] == "warn" and "2 GB" in c["detail"] and c["fix"]


def test_disk_space_that_cannot_be_read_warns(tmp_path):
    def broken(folder):
        raise OSError("device not ready")
    assert run(tmp_path, disk_free=broken)[1]["disk-space"]["status"] == "warn"


def test_the_real_disk_probe_walks_up_to_an_existing_folder(tmp_path):
    assert doctor._disk_free(tmp_path / "not" / "there" / "yet") > 0


@pytest.mark.parametrize("value,status", [(True, "pass"), (False, "warn"), (None, "warn")])
def test_windows_long_paths_is_reported_and_never_fails(tmp_path, value, status):
    c = run(tmp_path, platform="win32", long_paths=lambda: value)[1]["long-paths"]
    assert c["status"] == status
    if status == "warn":
        assert "LongPathsEnabled" in c["detail"] and "LongPathsEnabled" in c["fix"]


def test_long_paths_does_not_apply_off_windows(tmp_path):
    def never():
        raise AssertionError("the registry is not read off Windows")
    assert run(tmp_path, platform="linux", long_paths=never)[1]["long-paths"]["status"] == "pass"


def test_embedding_model_present_shows_path_and_size(tmp_path):
    c = run(tmp_path)[1]["embedding-model"]
    assert c["status"] == "pass" and "models" in c["detail"] and "MB" in c["detail"]


def test_embedding_model_missing_warns_with_the_pull_command(tmp_path):
    c = run(tmp_path, model_info=lambda: None)[1]["embedding-model"]
    assert c["status"] == "warn" and c["fix"] == "Run `brutal-scholar models pull`."


def test_the_real_model_probe_finds_an_onnx_file_in_the_app_home():
    from brutal_scholar.paths import models_dir
    assert doctor._model_info() is None
    folder = models_dir() / "fastembed" / "some-model"
    folder.mkdir(parents=True)
    (folder / "config.json").write_bytes(b"{}")
    assert doctor._model_info() is None
    (folder / "model.onnx").write_bytes(b"x" * 1000)
    info = doctor._model_info()
    assert info["bytes"] == 1002 and info["path"].endswith("/models")


@pytest.mark.parametrize("state,status", [("fresh", "pass"), ("empty", "pass"), ("missing", "warn"),
                                          ("stale", "warn")])
def test_index_status(tmp_path, state, status):
    c = run(tmp_path, index_state=lambda paths: {"state": state, "detail": "d."})[1]["index"]
    assert c["status"] == status
    if status == "warn":
        assert state in c["detail"] and "brutal-scholar index sync" in c["fix"]


def test_an_index_probe_that_raises_is_a_warning(tmp_path):
    def broken(paths):
        raise ValueError("bad manifest")
    assert run(tmp_path, index_state=broken)[1]["index"]["status"] == "warn"


def test_the_real_index_probe_reads_plain_files_only(tmp_path):
    from brutal_scholar.contracts import EMBED_DIM, RECIPE
    from brutal_scholar.fsutil import write_json_atomic
    from brutal_scholar.paths import DataPaths
    paths = DataPaths(tmp_path / "d").ensure()
    assert doctor._index_state(paths)["state"] == "empty"
    (paths.library / "some-paper").mkdir()
    (paths.library / "some-paper" / "entry.md").write_text("---\n---\n", encoding="utf-8")
    assert doctor._index_state(paths)["state"] == "missing"
    (paths.index / "lance" / "chunks.lance").mkdir(parents=True)
    write_json_atomic(paths.index_manifest, {"recipe": "an-older-recipe", "dim": EMBED_DIM, "embedder": "fake:384"})
    assert doctor._index_state(paths)["state"] == "stale"
    write_json_atomic(paths.index_manifest, {"recipe": RECIPE, "dim": EMBED_DIM, "embedder": "another-model"})
    assert doctor._index_state(paths)["state"] == "stale"       # the tests run with the fake embedder
    write_json_atomic(paths.index_manifest, {"recipe": RECIPE, "dim": EMBED_DIM, "embedder": f"fake:{EMBED_DIM}",
                                             "entries": 1, "rows": 2})
    state = doctor._index_state(paths)
    assert state["state"] == "fresh" and "1 entries" in state["detail"]


def test_the_index_check_agrees_with_a_real_ingest(cli, tmp_path, data_dir):
    from helpers.pdfgen import PAPERS, make_paper
    from brutal_scholar.paths import DataPaths
    make_paper(tmp_path / "pdfs" / "zebra.pdf", **PAPERS["zebra"])
    assert cli("ingest", tmp_path / "pdfs", "--offline", "--no-index")[0] == 0
    assert doctor._index_state(DataPaths(data_dir))["state"] == "missing"
    assert cli("index", "sync")[0] == 0
    assert doctor._index_state(DataPaths(data_dir))["state"] == "fresh"


# -- keys: names, never values -----------------------------------------------------------------

def test_key_like_variables_are_reported_by_name(tmp_path):
    _, checks = run(tmp_path, environ_names=lambda: ["PATH", "FAKE_API_KEY", "GITHUB_TOKEN",
                                                    "BRUTAL_SCHOLAR_HOME"])
    c = checks["key-variables"]
    assert c["status"] == "warn" and "FAKE_API_KEY" in c["detail"] and "GITHUB_TOKEN" in c["detail"]
    assert "PATH" not in c["detail"].replace("FAKE_API_KEY", "") and "BRUTAL_SCHOLAR_HOME" not in c["detail"]
    assert checks["anthropic-api-key"]["status"] == "pass"


def test_anthropic_api_key_gets_its_own_warning(tmp_path):
    _, checks = run(tmp_path, environ_names=lambda: ["ANTHROPIC_API_KEY"])
    c = checks["anthropic-api-key"]
    assert c["status"] == "warn"
    assert "headless and background runs would bill that key instead of your subscription" in c["detail"]
    assert checks["key-variables"]["status"] == "warn"


def test_a_planted_key_value_never_appears_with_the_real_environment_probe(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_API_KEY", "planted-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "planted-secret-too")
    result = doctor.run_checks(healthy(tmp_path, environ_names=doctor._environ_names))
    text = json.dumps(result)
    assert "FAKE_API_KEY" in text and "ANTHROPIC_API_KEY" in text
    assert "planted-secret" not in text
    assert by_id(result)["anthropic-api-key"]["status"] == "warn"


def test_the_command_never_prints_a_planted_key_value(cli, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_API_KEY", "planted-secret")
    code, out = cli("doctor")
    assert code == 0 and out["ok"] is True and out["command"] == "doctor"
    assert out["data"]["status"] in ("pass", "warn", "fail") and out["data"]["checks"]
    assert "planted-secret" not in json.dumps(out)
    assert "planted-secret" not in capsys.readouterr().err
    keys = {c["id"]: c for c in out["data"]["checks"]}["key-variables"]
    assert "FAKE_API_KEY" in keys["detail"], "the command scrubbed it, and doctor still names it"
    # The command's own safety switches are settings, not keys.
    assert "HF_HUB_DISABLE_IMPLICIT_TOKEN" not in keys["detail"] and "TOKENIZERS_PARALLELISM" not in keys["detail"]


def test_a_fresh_process_reports_the_key_name_and_not_its_value(tmp_path):
    """End to end in a real process: the command scrubs its environment first, and doctor
    still names the variable (from the interpreter's startup snapshot) without its value."""
    env = {"PYTHONPATH": str(SRC), "PYTHONUTF8": "1", "PATH": "",
           "BRUTAL_SCHOLAR_HOME": str(tmp_path / "app-home"), "BRUTAL_SCHOLAR_EMBEDDER": "fake",
           "FAKE_API_KEY": "planted-secret", "ANTHROPIC_API_KEY": "planted-secret-too", "CLAUDECODE": "1"}
    for name in ("SYSTEMROOT", "TEMP", "TMP"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    done = subprocess.run([sys.executable, "-c", "from brutal_scholar.cli import main; raise SystemExit(main())",
                           "doctor", "--json", "--data-dir", str(tmp_path)],
                          env=env, capture_output=True, timeout=300)
    out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
    assert done.returncode == 0, err
    assert "planted-secret" not in out and "planted-secret" not in err
    payload = json.loads(out.strip().splitlines()[-1])
    checks = {c["id"]: c for c in payload["data"]["checks"]}
    assert "FAKE_API_KEY" in checks["key-variables"]["detail"]
    assert "2 key-like" in checks["key-variables"]["detail"], "the two planted names and nothing else"
    assert "HF_HUB" not in checks["key-variables"]["detail"] and "TOKENIZERS" not in checks["key-variables"]["detail"]
    assert checks["anthropic-api-key"]["status"] == "warn"
    assert payload["data"]["harness"] == "claude-code" and payload["data"]["edition"] == "full edition"
    assert checks["python"]["status"] == "pass" and checks["lib-lancedb"]["status"] == "pass"
    assert checks["command"]["status"] == "fail", "PATH is empty in this process"


# -- harness and edition -----------------------------------------------------------------------

@pytest.mark.parametrize("names", [["CLAUDECODE"], ["CLAUDE_CODE_ENTRYPOINT", "PATH"], ["CLAUDE_PLUGIN_ROOT"],
                                   ["CLAUDE_CODE_OAUTH_TOKEN"]])
def test_claude_code_is_the_full_edition(tmp_path, names):
    result, checks = run(tmp_path, environ_names=lambda: names)
    assert result["harness"] == "claude-code" and result["edition"] == "full edition"
    assert "full edition" in checks["harness"]["detail"] and "TOKEN" not in checks["harness"]["detail"]


def test_anything_else_is_the_lite_edition(tmp_path):
    result, checks = run(tmp_path, environ_names=lambda: ["PATH", "CLAUDE_CONFIG_DIR_IS_NOT_A_SESSION", "TERM"])
    assert result["harness"] == "other" and result["edition"] == "lite edition"
    assert "lite edition" in checks["harness"]["detail"] and checks["harness"]["status"] == "pass"


@pytest.mark.parametrize("names,harness,label", [(["CURSOR_TRACE_ID", "PATH"], "cursor", "Cursor"),
                                                 (["CODEX_SANDBOX", "PATH"], "codex", "Codex")])
def test_cursor_and_codex_are_named_and_get_the_lite_edition(tmp_path, names, harness, label):
    result, checks = run(tmp_path, environ_names=lambda: names)
    assert result["harness"] == harness and result["edition"] == "lite edition"
    detail = checks["harness"]["detail"]
    assert label in detail and "lite edition" in detail
    assert "library search, a single-agent review and the submission checklist" in detail.lower()


def test_claude_code_wins_when_another_harness_left_its_names(tmp_path):
    result, _ = run(tmp_path, environ_names=lambda: ["CURSOR_TRACE_ID", "CLAUDECODE"])
    assert result["harness"] == "claude-code" and result["edition"] == "full edition"


# -- the command -------------------------------------------------------------------------------

def test_doctor_runs_before_setup(cli):
    code, out = cli("doctor", data=False)
    assert code == 0 and out["ok"] is True
    checks = {c["id"]: c for c in out["data"]["checks"]}
    assert checks["data-folder"]["status"] == "warn" and out["data"]["data_dir"] is None
    assert checks["installed-version"]["status"] == "warn"


def test_mark_installed_writes_the_version_file(cli):
    from brutal_scholar.paths import installed_version_file
    code, out = cli("doctor", "--mark-installed", __version__, data=False)
    assert code == 0 and out["data"]["marked"] == __version__
    assert installed_version_file().read_bytes() == (__version__ + "\n").encode()
    code, out = cli("doctor", data=False)
    checks = {c["id"]: c for c in out["data"]["checks"]}
    assert checks["installed-version"]["status"] == "pass"


@pytest.mark.parametrize("version", ["9.9.9", "", "not a version", "../../x"])
def test_mark_installed_refuses_another_version(cli, version):
    from brutal_scholar.paths import installed_version_file
    code, out = cli("doctor", "--mark-installed", version, data=False)
    assert code == 2 and out["ok"] is False and out["error"]["fix"]
    assert not installed_version_file().exists()


def test_probe_sources_is_a_stub_that_contacts_nothing(cli):
    code, out = cli("doctor", "--probe-sources")
    assert code == 0 and out["data"]["sources"]["probed"] is False
    assert any("another workstream" in w for w in out["warnings"])


def test_doctor_module_imports_no_third_party_library_at_import_time():
    code = ("import sys; import brutal_scholar.doctor; "
            "bad = [m for m in ('numpy', 'lancedb', 'fastembed', 'pypdf', 'yaml', 'bs4', 'rapidfuzz', 'pyarrow') "
            "if m in sys.modules]; print(bad); raise SystemExit(1 if bad else 0)")
    env = {"PYTHONPATH": str(SRC)}
    if os.environ.get("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=120)
    assert done.returncode == 0, done.stdout.decode()
