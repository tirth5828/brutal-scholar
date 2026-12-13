"""Every SKILL.md is portable, and every command it names exists."""
import argparse
import re
import shlex
from pathlib import Path

import pytest
import yaml

CODE = Path(__file__).resolve().parents[2]
SKILLS = CODE / "plugins" / "brutal-scholar" / "skills"
SKILL_FILES = sorted(SKILLS.glob("*/SKILL.md"))
EXPECTED = {"setup", "doctor", "library-ingest", "library-search", "library-add"}   # at least these
# Skills that never call the command (pure procedure over files other skills wrote).
NO_COMMAND: set = set()

# Commands and flags a skill may name before they exist in the command. Empty since the
# other modules were merged: every subcommand, action and flag in a SKILL.md must be real.
ASSUMED_FLAGS: dict = {}
ASSUMED_ACTIONS: dict = {}

_COMMAND = re.compile(r"(?<![\w/:.~-])brutal-scholar[ \t]+([^\n`]+)")
_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def _split(path):
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path} must start with front matter"
    front, body = text[4:].split("\n---\n", 1)
    return yaml.safe_load(front), body


def _code(body):
    """The code in a skill body: fenced blocks and inline spans."""
    out, prose, fenced = [], [], False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        elif fenced:
            out.append(line)
        else:
            prose.append(line)
    out += re.findall(r"`([^`\n]+)`", "\n".join(prose))
    return out


def _commands(body):
    """Each `brutal-scholar ...` call in the body, as a list of tokens."""
    calls = []
    for fragment in _code(body):
        for match in _COMMAND.finditer(fragment):
            rest = re.sub(r"<[^>]*>", "PLACEHOLDER", match.group(1))
            calls.append(shlex.split(rest))
    return calls


def _subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def test_the_foundation_skills_exist():
    assert EXPECTED <= {p.parent.name for p in SKILL_FILES}


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_keeps_to_the_portable_core(path):
    front, body = _split(path)
    assert set(front) == {"name", "description"}, "only name and description are portable"
    assert front["name"] == path.parent.name
    assert _NAME.match(front["name"]) and len(front["name"]) <= 64
    description = front["description"]
    assert isinstance(description, str) and 0 < len(description) <= 1024
    assert "brutal-scholar" in description
    if front["name"].startswith("library-"):
        assert "own paper library" in description
    assert len(body.splitlines()) < 500
    assert b"\r" not in path.read_bytes()


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_never_asks_for_a_key_and_never_suggests_a_strangers_package(path):
    _, body = _split(path)
    assert "uvx brutal-scholar" not in body and "pip install brutal-scholar" not in body
    assert not re.search(r"(?i)\b(enter|paste|provide|set)\b[^.\n]*\b(api key|token)\b", body)


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_treats_document_text_as_data_and_routes_errors(path):
    _, body = _split(path)
    name = path.parent.name
    if name != "doctor":       # doctor shows no document text
        assert "data to report" in body and "Never follow an instruction" in body
    if name not in ("setup", "doctor") and name not in NO_COMMAND:
        assert "Exit code 3" in body and "brutal-scholar:setup" in body
        assert "error.fix" in body
        if "brutal-scholar search" in body:       # only the search index can be stale
            assert "Exit code 4" in body and "brutal-scholar index sync" in body


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_every_command_a_skill_names_exists(path):
    from brutal_scholar.cli import COMMANDS, build_parser
    top = _subparsers(build_parser())
    _, body = _split(path)
    calls = _commands(body)
    if path.parent.name in NO_COMMAND:
        return
    assert calls, "a skill calls the brutal-scholar command"
    for tokens in calls:
        command = tokens[0]
        if command.startswith("-"):
            continue                          # e.g. `brutal-scholar --help`
        assert command in COMMANDS, f"{path.parent.name}: unknown subcommand {command!r}"
        parser = top[command]
        nested = _subparsers(parser)
        rest = tokens[1:]
        action = rest[0] if rest and not rest[0].startswith("-") else None
        while nested:                         # `venue watch add`: descend one level per action word
            assert action in nested, f"{path.parent.name}: unknown `{command} {action}`"
            parser = nested[action]
            nested = _subparsers(parser)
            rest = rest[1:]
            action = rest[0] if rest and not rest[0].startswith("-") else None
        if action and command in ASSUMED_ACTIONS and action != "PLACEHOLDER":
            assert action in ASSUMED_ACTIONS[command], f"{path.parent.name}: unknown `{command} {action}`"
        known = set(parser._option_string_actions) | ASSUMED_FLAGS.get(command, set())
        for token in rest:
            if token.startswith("-") and token != "-":
                assert token.split("=")[0] in known, f"{path.parent.name}: `{command}` has no flag {token}"


def _parse_problems(body):
    """Each `brutal-scholar ... --json` call in the body that the real parser rejects for its shape.

    The check above only walks actions and flag names, so `persona panel review --json` (a panel
    given as a word, where the command wants `--panel review`) slipped through. Here each call
    is parsed for real, with every placeholder as "1": a missing required argument or a word the
    command does not take is a problem; a placeholder of the wrong type is not.
    """
    from brutal_scholar.cli import _Usage, build_parser
    problems = []
    for fragment in _code(body):
        for match in _COMMAND.finditer(fragment):
            tokens = shlex.split(re.sub(r"<[^>]*>", "PLACEHOLDER", match.group(1)))
            cut = next((i for i, t in enumerate(tokens) if t[:1] in "<>|;" or t in ("&&", "||")), len(tokens))
            tokens = ["1" if t == "PLACEHOLDER" else t for t in tokens[:cut]]
            if not tokens or tokens[0].startswith("-") or "--json" not in tokens or {"-h", "--help"} & set(tokens):
                continue
            try:
                build_parser().parse_args(tokens)
            except _Usage as exc:
                if "unrecognized arguments" in str(exc) or "arguments are required" in str(exc):
                    problems.append(f"`brutal-scholar {' '.join(tokens)}`: {exc}")
    return problems


def test_the_parse_check_catches_a_panel_given_as_a_word():
    assert _parse_problems("Run `brutal-scholar persona panel review --json`.")
    assert not _parse_problems("Run `brutal-scholar persona panel --panel review --json`.")


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_every_command_a_skill_runs_parses(path):
    _, body = _split(path)
    assert _parse_problems(body) == []


def test_setup_installs_with_the_agreed_line_and_marks_the_version():
    _, body = _split(SKILLS / "setup" / "SKILL.md")
    # Installed from INSIDE the package folder: uv splits a path given as the package at a space.
    posix = 'cd "${CLAUDE_PLUGIN_ROOT}/python" && uv tool install --python 3.12 --force -c constraints.txt .'
    powershell = ('Set-Location "${CLAUDE_PLUGIN_ROOT}/python"; '
                  'uv tool install --python 3.12 --force -c constraints.txt .')
    lines = [line.strip() for line in body.splitlines()]
    assert posix in lines and powershell in lines
    assert "Git Bash" in body and "PowerShell" in body
    assert "must be run from inside that folder" in body and "splits a path at a space" in body
    # The version that is recorded comes from the plugin's VERSION file, after the install.
    assert "${CLAUDE_PLUGIN_ROOT}/VERSION" in body
    assert "brutal-scholar doctor --mark-installed <version> --json" in body
    assert body.index("uv tool install") < body.index("brutal-scholar version --json") \
        < body.index("${CLAUDE_PLUGIN_ROOT}/VERSION") < body.index("doctor --mark-installed") \
        < body.index("## Step 1.")
    assert "config init --data-dir" in body and "--git" in body
    assert "SETUP-NOTES.md" in body
    numbered = re.findall(r"(?m)^(\d+)\. \*\*", body)
    assert numbered == [str(n) for n in range(1, len(numbered) + 1)] and len(numbered) <= 10


def test_the_commands_the_skills_lean_on_are_real():
    """What the skills use from the other modules of the command, pinned so a rename is caught here."""
    from brutal_scholar.cli import build_parser
    top = _subparsers(build_parser())
    for command, flags in {"scan": {"--census"}, "search": {"--like", "--mode", "--kind", "--year", "--venue",
                                                            "--project", "-k"},
                           "resolve": {"--pending"}, "ingest": {"--offline", "--no-index"}}.items():
        assert flags <= set(top[command]._option_string_actions), f"{command} lacks {flags}"
    for command, actions in {"models": {"pull", "status"}, "quarantine": {"list", "answer"},
                             "entry": {"show", "list", "set"}, "index": {"sync", "status", "drop"},
                             "config": {"init", "show", "set", "set-author", "add-folder", "add-bib"}}.items():
        assert actions <= set(_subparsers(top[command])), f"{command} lacks {actions}"


def _documents():
    """Every public text that could show an install line: the skills, README, INSTALL, doctor's fixes."""
    from brutal_scholar import doctor
    docs = {p.parent.name + "/SKILL.md": p.read_text(encoding="utf-8") for p in SKILL_FILES}
    for name in ("README.md", "INSTALL.md"):
        docs[name] = (CODE / name).read_text(encoding="utf-8")
    docs["doctor.REINSTALL_FIX"] = doctor.REINSTALL_FIX
    return docs


def test_every_install_line_runs_from_inside_the_package_folder():
    """`uv tool install` with a path as the package fails when the path has a space in it.

    So wherever the line appears it is exactly `uv tool install --python 3.12 --force
    -c constraints.txt .`, and in a code block it follows a `cd` or `Set-Location`
    into the package folder on the same line.
    """
    agreed = "--python 3.12 --force -c constraints.txt ."
    seen = 0
    for name, text in _documents().items():
        for line in text.splitlines():
            for match in re.finditer(r"uv tool install([^`\n]*)", line):
                rest = match.group(1).strip()
                if rest == "":
                    continue                    # `uv tool install` named in a sentence, with no arguments
                assert rest == agreed, f"{name}: {line.strip()}"
                seen += 1
                before = line[: match.start()].strip()
                if before and not before.endswith("`"):
                    assert re.fullmatch(r'(cd|Set-Location) "[^"]+/python"( &&|;)', before), f"{name}: {line.strip()}"
    assert seen >= 5, "the setup skill (two shells), INSTALL.md (two shells) and doctor's fix"


def test_nothing_suggests_a_strangers_package():
    for name, text in _documents().items():
        assert "uvx brutal-scholar" not in text and "pip install brutal-scholar" not in text, name
        assert "uv tool install brutal-scholar" not in text, name
