"""The session-start hook: one line of context when setup is needed, silence otherwise."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CODE = Path(__file__).resolve().parents[2]
PLUGIN = CODE / "plugins" / "brutal-scholar"
HOOKS = PLUGIN / "hooks"
SCRIPT = HOOKS / "session-start"
VERSION = (PLUGIN / "VERSION").read_text(encoding="utf-8").strip()


def _find_bash():
    """A real bash, or None. On Windows the WSL launcher in System32 does not count."""
    if os.name != "nt":
        return shutil.which("bash")
    candidates = [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(os.path.join(local, "Programs", "Git", "bin", "bash.exe"))
    for c in candidates:
        if os.path.isfile(c):
            return c
    found = shutil.which("bash")
    if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
        return found
    return None


BASH = _find_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="bash is not available")


def _run(script=SCRIPT, args=(), **env):
    """Run the hook with an EMPTY PATH: it must work on shell builtins alone."""
    full = {"PATH": ""}
    if os.name == "nt" and os.environ.get("SYSTEMROOT"):
        full["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    full.update({k: str(v) for k, v in env.items()})
    done = subprocess.run([BASH, script.as_posix(), *args], env=full, capture_output=True, timeout=60)
    return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")


def _context(stdout):
    payload = json.loads(stdout)
    assert list(payload) == ["hookSpecificOutput"]
    assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return payload["hookSpecificOutput"]["additionalContext"]


def _app_home(home, installed=None, pointer=True):
    app = home / ".brutal-scholar"
    app.mkdir(parents=True)
    if pointer:
        (app / "config.json").write_text('{"data_dir": "somewhere"}\n', encoding="utf-8", newline="\n")
    if installed is not None:
        (app / "installed-version").write_bytes(installed)
    return app


# -- the files ---------------------------------------------------------------------------------

def test_hooks_json_registers_one_session_start_hook():
    config = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
    assert list(config["hooks"]) == ["SessionStart"]
    (group,) = config["hooks"]["SessionStart"]
    assert group["matcher"] == "startup|clear|compact"
    (hook,) = group["hooks"]
    assert hook["type"] == "command"
    assert "${CLAUDE_PLUGIN_ROOT}/hooks/run-hook.cmd" in hook["command"] and "session-start" in hook["command"]
    assert (HOOKS / "run-hook.cmd").is_file() and SCRIPT.is_file()


@pytest.mark.parametrize("name", ["session-start", "run-hook.cmd", "hooks.json"])
def test_hook_files_have_lf_endings(name):
    assert b"\r" not in (HOOKS / name).read_bytes()


def test_hook_script_uses_shell_builtins_only():
    text = SCRIPT.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    for word in ("python", "python3", "uv", "uvx", "jq", "node", "curl", "cat", "sed", "awk", "grep", "dirname"):
        assert not re.search(rf"(?i)(?<![\w-]){re.escape(word)}(?![\w-])", text), f"the hook mentions {word}"
    assert "$(" not in text and "`" not in text, "no command substitution: each one forks"
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert not any(re.search(r"(?<!\|)\|(?!\|)", line) for line in code if "*/*|*" not in line), "no pipes"


# -- the three branches ------------------------------------------------------------------------

@needs_bash
def test_no_pointer_says_not_set_up(tmp_path):
    code, out, err = _run(HOME=tmp_path)
    assert code == 0 and err == ""
    context = _context(out)
    assert "not set up" in context and "/brutal-scholar:setup" in context
    assert out.count("additionalContext") == 1 and "\n" not in context


@needs_bash
def test_version_differs_says_out_of_date(tmp_path):
    _app_home(tmp_path, installed=b"0.0.1\n")
    code, out, err = _run(HOME=tmp_path)
    assert code == 0 and err == ""
    context = _context(out)
    assert "out of date" in context and "/brutal-scholar:setup" in context
    assert "0.0.1" in context and VERSION in context
    assert out.count("additionalContext") == 1


@needs_bash
def test_missing_installed_version_says_out_of_date(tmp_path):
    _app_home(tmp_path)
    code, out, _ = _run(HOME=tmp_path)
    assert code == 0 and "out of date" in _context(out) and "not recorded" in out


@needs_bash
@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b""])
def test_all_fine_prints_nothing(tmp_path, ending):
    _app_home(tmp_path, installed=VERSION.encode() + ending)
    assert _run(HOME=tmp_path) == (0, "", "")


@needs_bash
def test_falls_back_to_userprofile(tmp_path):
    empty, profile = tmp_path / "home", tmp_path / "profile"
    empty.mkdir()
    _app_home(profile, installed=VERSION.encode() + b"\n")
    assert _run(HOME=empty, USERPROFILE=profile) == (0, "", "")


@needs_bash
def test_follows_the_app_home_override(tmp_path):
    app = _app_home(tmp_path / "elsewhere", installed=VERSION.encode() + b"\n")
    assert _run(HOME=tmp_path, BRUTAL_SCHOLAR_HOME=app) == (0, "", "")


@needs_bash
def test_a_home_that_does_not_exist_still_exits_zero(tmp_path):
    # HOME is always set here: without it, Git Bash fills in the real home folder.
    code, out, _ = _run(HOME=tmp_path / "nobody", USERPROFILE=tmp_path / "nobody-either")
    assert code == 0 and "not set up" in _context(out)


@needs_bash
def test_a_hostile_installed_version_cannot_break_the_json(tmp_path):
    _app_home(tmp_path, installed=b'1.0"}\\ , "x": "y\n')
    code, out, _ = _run(HOME=tmp_path)
    assert code == 0 and "out of date" in _context(out)


@needs_bash
def test_the_wrapper_runs_the_script(tmp_path):
    code, out, _ = _run(HOOKS / "run-hook.cmd", ("session-start",), HOME=tmp_path)
    assert code == 0 and "not set up" in _context(out)
    assert _run(HOOKS / "run-hook.cmd", (), HOME=tmp_path)[0] == 0
