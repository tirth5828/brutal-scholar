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
EXPECTED = {"setup", "doctor", "library-ingest", "library-search", "library-add"}

# Commands and flags the skills use that OTHER workstreams provide. A skill may
# use these before they exist in this tree; everything else must exist here.
ASSUMED_FLAGS = {"scan": {"--census"}, "search": {"--like"}, "resolve": {"--pending"}}
ASSUMED_ACTIONS = {"models": {"pull", "status"}, "quarantine": {"list", "answer"},
                   "entry": {"show", "list", "set"}, "index": {"sync", "status", "drop"}}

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


def test_the_five_skills_exist():
    assert {p.parent.name for p in SKILL_FILES} == EXPECTED


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_keeps_to_the_portable_core(path):
    front, body = _split(path)
    assert set(front) == {"name", "description"}, "only name and description are portable"
    assert front["name"] == path.parent.name
    assert _NAME.match(front["name"]) and len(front["name"]) <= 64
    description = front["description"]
    assert isinstance(description, str) and 0 < len(description) <= 1024
    assert "brutal-scholar" in description and "own paper library" in description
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
    if name not in ("setup", "doctor"):
        assert "Exit code 3" in body and "brutal-scholar:setup" in body
        assert "Exit code 4" in body and "brutal-scholar index sync" in body
        assert "error.fix" in body


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_every_command_a_skill_names_exists(path):
    from brutal_scholar.cli import COMMANDS, build_parser
    top = _subparsers(build_parser())
    _, body = _split(path)
    calls = _commands(body)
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
        if nested:
            assert action in nested, f"{path.parent.name}: unknown `{command} {action}`"
            parser = nested[action]
        elif action and command in ASSUMED_ACTIONS and action != "PLACEHOLDER":
            assert action in ASSUMED_ACTIONS[command], f"{path.parent.name}: unknown `{command} {action}`"
        known = set(parser._option_string_actions) | ASSUMED_FLAGS.get(command, set())
        for token in rest:
            if token.startswith("-") and token != "-":
                assert token.split("=")[0] in known, f"{path.parent.name}: `{command}` has no flag {token}"


def test_setup_installs_with_the_agreed_line_and_marks_the_version():
    _, body = _split(SKILLS / "setup" / "SKILL.md")
    assert ('uv tool install --python 3.12 --force -c "${CLAUDE_PLUGIN_ROOT}/python/constraints.txt" '
            '"${CLAUDE_PLUGIN_ROOT}/python"') in body
    assert "brutal-scholar doctor --mark-installed" in body
    assert "config init --data-dir" in body and "--git" in body
    assert "SETUP-NOTES.md" in body
    numbered = re.findall(r"(?m)^(\d+)\. \*\*", body)
    assert numbered == [str(n) for n in range(1, len(numbered) + 1)] and len(numbered) <= 10


@pytest.mark.xfail(reason="scan --census, search --like, resolve --pending, models pull|status and "
                          "quarantine list|answer come from other workstreams; this passes once they are merged",
                   strict=False)
def test_assumed_commands_from_other_workstreams_are_real():
    from brutal_scholar.cli import build_parser
    top = _subparsers(build_parser())
    for command, flags in ASSUMED_FLAGS.items():
        assert flags <= set(top[command]._option_string_actions), f"{command} lacks {flags}"
    for command, actions in ASSUMED_ACTIONS.items():
        assert actions <= set(_subparsers(top[command])), f"{command} lacks {actions}"
