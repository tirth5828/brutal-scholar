"""The library-watch skill: a pass explained, and a scheduled task only after the user's yes."""
from pathlib import Path

SKILL = (Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "library-watch"
         / "SKILL.md").read_text(encoding="utf-8")


def test_a_scheduled_task_needs_an_explicit_yes_in_the_session():
    assert "only after a yes" in SKILL.lower() or "only after the user says yes" in SKILL
    assert "Never create, change or remove a scheduled task on your own" in SKILL
    assert "explicit yes in this conversation" in SKILL


def test_both_schedulers_and_how_to_stop_them():
    assert "Register-ScheduledTask" in SKILL and "Unregister-ScheduledTask" in SKILL
    assert "crontab" in SKILL and "grep -v 'watcher run --once'" in SKILL
    assert "watcher run --once --json" in SKILL and "data.command" in SKILL


def test_the_pass_and_its_outcomes_are_explained():
    for word in ("--dry-run", "busy", "nothing-to-watch", "watcher status", "drop folder", "offline switch"):
        assert word in SKILL, word
