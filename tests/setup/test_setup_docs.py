"""The promises in the setup skills, README, INSTALL and the licence note (workstream J).

These check the contract of each text: the steps and commands it must carry, the
privacy rules it must state, and that every command it names exists.
"""
import argparse
import fnmatch
import json
import re
import shlex
from pathlib import Path

import pytest

CODE = Path(__file__).resolve().parents[2]
PLUGIN = CODE / "plugins" / "brutal-scholar"
SKILLS = PLUGIN / "skills"


def body(name: str) -> str:
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    return text.split("\n---\n", 1)[1]


def readme() -> str:
    return (CODE / "README.md").read_text(encoding="utf-8")


def install() -> str:
    return (CODE / "INSTALL.md").read_text(encoding="utf-8")


# -- every command a doc names exists ---------------------------------------------------------------

_COMMAND = re.compile(r"(?<![\w/:.~-])brutal-scholar[ \t]+([^\n`]+)")


def _code(text: str) -> list[str]:
    out, prose, fenced = [], [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        elif fenced:
            out.append(line)
        else:
            prose.append(line)
    return out + re.findall(r"`([^`\n]+)`", "\n".join(prose))


def _subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


@pytest.mark.parametrize("name", ["README.md", "INSTALL.md"])
def test_every_command_the_docs_name_exists(name):
    from brutal_scholar.cli import COMMANDS, build_parser
    top = _subparsers(build_parser())
    calls = []
    for fragment in _code((CODE / name).read_text(encoding="utf-8")):
        for match in _COMMAND.finditer(fragment):
            calls.append(shlex.split(re.sub(r"<[^>]*>", "PLACEHOLDER", match.group(1))))
    assert calls
    for tokens in calls:
        if tokens[0].startswith("-"):
            continue
        assert tokens[0] in COMMANDS, f"{name}: unknown subcommand {tokens[0]!r}"
        parser, rest = top[tokens[0]], tokens[1:]
        while _subparsers(parser):
            assert rest and rest[0] in _subparsers(parser), f"{name}: unknown action in {tokens}"
            parser, rest = _subparsers(parser)[rest[0]], rest[1:]
        for token in rest:
            if token.startswith("-") and token != "-":
                assert token.split("=")[0] in parser._option_string_actions, f"{name}: no flag {token}"


# -- setup ------------------------------------------------------------------------------------------

def test_setup_asks_the_core_round_with_defaults():
    text = body("setup")
    questions = re.findall(r"(?m)^(\d+)\. \*\*(.+?)\*\*(.*)$", text)
    assert 1 <= len(questions) <= 10
    joined = " ".join(q[1] + q[2] for q in questions).lower()
    for topic in ("author", "paper folders", "field", "data folder", "sources", "embedding model", "venues",
                  "capture", "idea runner", "daily budget", "panel"):
        assert topic in joined, topic
    for number, title, rest in questions:
        assert re.search(r"(?i)\b(default|guess)\b", rest), f"question {number} has a default"


def test_setup_states_the_edition_offers_the_demo_and_names_other_suites():
    text = body("setup")
    assert "full edition" in text and "lite edition" in text and "data.harness" in text
    assert "Library search, a single-agent review and the submission checklist" in text
    assert "try the demo first" in text and "`brutal-scholar:demo`" in text
    assert text.index("## Step 2. Offer the demo first") < text.index("## Step 4.")
    assert "two tools may answer the same request" in text and "Do not open any of them" in text


def test_setup_applies_every_answer_with_a_real_command():
    text = body("setup")
    for command in ("brutal-scholar venue find", "brutal-scholar venue watch add <key> --year <year>",
                    "brutal-scholar config set-venue-constraints", "brutal-scholar config set capture_channel",
                    "brutal-scholar config set drop_folder", "brutal-scholar config set idea_daily_runs",
                    "brutal-scholar persona cap"):
        assert command in text, command


def test_setup_ends_with_a_real_first_run_and_its_notes():
    text = body("setup")
    step6 = text[text.index("## Step 6."):text.index("## Step 7.")]
    for command in ("brutal-scholar ingest --json", "brutal-scholar search", "brutal-scholar board build --json"):
        assert command in step6, command
    assert "`brutal-scholar:idea-runner`" in step6 and "explicit yes" in step6
    step7 = text[text.index("## Step 7."):text.index("## Optional modules")]
    assert "SETUP-NOTES.md" in step7 and "Other research skills found" in step7


def test_setup_offers_every_optional_module():
    text = body("setup")
    modules = text[text.index("## Optional modules"):text.index("## Reruns")]
    for heading in ("### Venues", "### Personas", "### Collaboration", "### Cloud", "### Keys"):
        assert heading in modules, heading
    for command in ("brutal-scholar persona set-model", "brutal-scholar persona cap",
                    "brutal-scholar collab team add", "brutal-scholar collab person add"):
        assert command in modules, command
    assert "`brutal-scholar:persona-forge`" in modules
    collab = modules[modules.index("### Collaboration"):modules.index("### Cloud")]
    assert "/mcp" in collab and "Never read mail" in collab and "brutal-scholar:confirm-and-send" in collab
    cloud = modules[modules.index("### Cloud"):modules.index("### Keys")]
    assert "not in v1" in cloud and "Ideas" in cloud and "never mirrored" in cloud
    keys = modules[modules.index("### Keys"):]
    assert "Semantic Scholar" in keys and "OpenReview" in keys and "later and opt-in" in keys
    assert "nothing reads a key from the environment" in keys


def test_setup_is_still_safe_to_rerun():
    text = body("setup")
    reruns = text[text.index("## Reruns"):]
    assert "Start at step 0 every time" in reruns and "not moved or deleted" in reruns


# -- doctor -----------------------------------------------------------------------------------------

def test_the_doctor_skill_names_every_check_the_command_makes():
    from brutal_scholar import doctor
    text = body("doctor")
    for check in ("config", "personas", "watch-list", "venue-cache", "deadlines", "drop-folder", "inbox",
                  "idea-queue", "board", "outbound-log", "anthropic-api-key", "harness"):
        assert f"`{check}`" in text, check
    assert "data.notes" in text and "/mcp" in text and "Never probe a connector" in text
    assert "brutal-scholar:report-issue" in text
    assert {n["id"] for n in doctor.NOTES} == {"connectors", "sign-in"}


# -- the idea runner ----------------------------------------------------------------------------------

def _script(text: str, language: str) -> str:
    match = re.search(rf"```{language}\n(.*?)```", text, re.S)
    assert match, language
    return match.group(1)


def test_the_idea_runner_gives_exact_commands_for_each_system():
    text = body("idea-runner")
    for needle in ("Register-ScheduledTask", "-AtLogOn", "-StartWhenAvailable", "-MultipleInstances IgnoreNew",
                   "Unregister-ScheduledTask",
                   "launchctl bootstrap gui/$(id -u)", "RunAtLoad", "StartCalendarInterval", "launchctl bootout",
                   "systemctl --user daemon-reload && systemctl --user enable --now brutal-scholar-ideas.timer",
                   "Persistent=true", "systemctl --user disable --now", "crontab", "flock -n"):
        assert needle in text, needle


def test_the_idea_runner_runs_the_pipeline_headless_and_never_bills_an_api_account():
    text = body("idea-runner")
    ps, sh = _script(text, "powershell"), _script(text, "bash")
    for script in (ps, sh):
        assert "-p" in script and "brutal-scholar:idea-pipeline" in script and "--output-format json" in script
        assert '"Bash(brutal-scholar:*)"' in script and "idea queue --json" in script
        assert "logs" in script and "idea-runner" in script
    assert "Remove-Item Env:ANTHROPIC_API_KEY" in ps and "unset ANTHROPIC_API_KEY" in sh
    who = text[text.index("## Who pays for a run"):text.index("## Step 1.")]
    assert "subscription" in who and "API account" in who and "idea_daily_runs" in who


def test_the_idea_runner_creates_nothing_without_an_explicit_yes():
    text = body("idea-runner")
    assert "Only on a machine the user owns" in text and "cloud machine" in text
    step4 = text[text.index("## Step 4."):text.index("## Reading the logs")]
    assert "explicit yes" in step4 and "create nothing" in step4
    assert "second yes" in step4, "a test run uses the plan: it needs its own yes"
    assert text.index("## Step 4.") > text.index("Register-ScheduledTask"), "shown before it is run"


def test_the_runner_scripts_read_the_real_queue_output(cli, data_dir, monkeypatch):
    """The shell script decides from `idea queue --json` without a JSON parser: its three `case` patterns
    (the command worked; nothing waits; the budget is spent) are checked against the real output."""
    import contextlib
    import io
    import sys
    assert cli("config", "init")[0] == 0
    lines = [p for p in _script(body("idea-runner"), "bash").splitlines() if p.lstrip().startswith('case "$QUEUE"')]
    assert len(lines) == 3
    ok_pattern, empty, spent = (re.match(r'\s*case "\$QUEUE" in (.+?)\)', line).group(1).replace("'", "")
                                for line in lines)

    def queue() -> str:
        from brutal_scholar.cli import main
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--data-dir", str(data_dir), "--json", "idea", "queue"])
        return buf.getvalue().strip().splitlines()[-1]

    out = queue()
    assert fnmatch.fnmatchcase(out, ok_pattern) and fnmatch.fnmatchcase(out, empty)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"a seed"), encoding="utf-8"))
    assert cli("idea", "capture", "-", "--via", "chat")[0] == 0
    out = queue()
    assert not fnmatch.fnmatchcase(out, empty) and not fnmatch.fnmatchcase(out, spent), "a run would start"
    assert cli("config", "set", "idea_daily_runs", "0")[0] == 0
    out = queue()
    assert fnmatch.fnmatchcase(out, spent), "the budget is spent: Claude is not started"
    q = json.loads(out)["data"]
    assert q["next"]["starts_run"] is True and q["may_start_full_run"] is False, "the fields the PowerShell reads"


# -- follow-up and report-issue -----------------------------------------------------------------------

def test_follow_up_loads_a_run_and_cites_its_artifacts():
    text = body("follow-up")
    for command in ("brutal-scholar review list --json", "brutal-scholar review status <dir> --json",
                    "brutal-scholar idea show <id> --json", "brutal-scholar collab docs --kind meeting --json"):
        assert command in text, command
    for kind in ("review", "idea", "submission", "meeting"):
        assert kind in text.lower()
    assert "Cite every part of the answer" in text and "The run does not say" in text
    assert "Never edit an existing artifact" in text


def test_report_issue_keeps_research_out_and_never_posts():
    text = body("report-issue")
    assert "brutal-scholar doctor --redact --json" in text and "brutal-scholar version --json" in text
    assert "${CLAUDE_PLUGIN_ROOT}/VERSION" in text
    never = text[text.index("## What never goes in the draft"):text.index("## Step 1.")]
    for item in ("Idea content", "Draft text", "review findings", "Mail", "home folder", "`~`"):
        assert item in never, item
    assert "Never post it" in text and "never run `gh`" in text
    assert "gh issue" not in text and "gh api" not in text
    assert "issues/issue-" in text and "Check every line" in text


# -- README, INSTALL and the licence --------------------------------------------------------------------

SKILL_NAMES = {p.parent.name for p in SKILLS.glob("*/SKILL.md")} | {
    # frozen surfaces still being built in other workstreams
    "prior-work-search", "brutal-paper-review", "integrity-scan", "manuscript-read", "rubric-build",
    "technical-audit", "language-check", "score-and-verdict", "salvage-plan", "re-present", "review-diff"}


def test_readme_tours_every_skill():
    text = readme()
    missing = sorted(n for n in SKILL_NAMES if f"`{n}`" not in text)
    assert not missing, missing


def test_readme_says_what_it_needs_and_who_it_is_for():
    text = readme()
    for needle in ("## Who it is for", "multi-collaborator", "A Claude subscription", "No LLM API key", "uv",
                   "embedding model", "Gmail and Google Calendar connectors", "## Try the demo first",
                   "/brutal-scholar:demo"):
        assert needle in text, needle
    update = [line for line in text.splitlines() if line.startswith("claude plugin update")]
    assert update == ["claude plugin update brutal-scholar@brutal-scholar-marketplace"], "one line"


def test_readme_says_what_leaves_the_machine():
    text = readme()
    part = text[text.index("## What leaves your machine"):text.index("## Your files")]
    for needle in ("at most 300 characters", "reference metadata", "Your ideas, drafts and reviews themselves "
                   "never do", "logs/outbound.jsonl", "logs/sent.jsonl", "embargo", "offline",
                   "never leave the machine", "id and state only", "Claude itself"):
        assert needle in part, needle


def test_readme_credits_every_source_as_its_terms_ask():
    text = readme()
    credits = text[text.index("## Credits"):text.index("## Licence")]
    assert "Thank you to arXiv for use of its open access interoperability." in credits
    for needle in ("OpenAlex", "CC0", "Priem", "2205.01833", "Crossref", "CORE", "Knoth", "dblp",
                   "CC0 1.0", "ccf-deadlines", "ccfddl", "MIT licence"):
        assert needle in credits, needle


def test_readme_credits_every_demo_paper_with_its_licence():
    manifest = json.loads((PLUGIN / "demo" / "manifest.json").read_text(encoding="utf-8"))
    labels = {"http://creativecommons.org/licenses/by/4.0/": "CC BY 4.0",
              "http://creativecommons.org/licenses/by-sa/4.0/": "CC BY-SA 4.0",
              "http://creativecommons.org/publicdomain/zero/1.0/": "CC0 1.0"}
    rows = {line for line in readme().splitlines() if line.startswith("| ") and "arXiv:" in line}
    assert len(manifest["papers"]) == 21
    for paper in manifest["papers"]:
        row = [r for r in rows if f"arXiv:{paper['arxiv']}{paper['version']}" in r]
        assert len(row) == 1, paper["arxiv"]
        assert labels[paper["licence"]] in row[0] and paper["authors"][0] in row[0], paper["arxiv"]
    assert "demo/manifest.json" in readme()


def test_the_licence_is_mit_and_every_manifest_says_so():
    text = (CODE / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License\n") and "Copyright (c) 2026 " in text
    assert "THE SOFTWARE IS PROVIDED \"AS IS\"" in text
    assert "[LICENSE](LICENSE)" in readme() and "MIT licence" in readme()
    assert not (CODE / "LICENSE-PENDING.md").exists() and "LICENSE-PENDING" not in readme()
    assert json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["license"] == "MIT"
    assert re.search(r'^license = "MIT"$', (PLUGIN / "python" / "pyproject.toml").read_text(encoding="utf-8"), re.M)


def test_readme_has_no_marketing_language():
    words = ("powerful", "seamless", "revolutionary", "cutting-edge", "supercharge", "blazing", "effortless",
             "game-changing", "state-of-the-art")
    text = readme().lower()
    assert not [w for w in words if w in text]


def test_install_covers_the_new_pieces():
    text = install()
    for needle in ("lite edition", "has not been tested outside Claude Code", "brutal-scholar:idea-runner",
                   "try the demo first", "at most 10 numbered guesses", "Never create a scheduled task",
                   "/mcp", "library-search", "submission-package", "brutal-paper-review"):
        assert needle in text, needle
