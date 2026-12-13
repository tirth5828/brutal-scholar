"""ADR 0006 in the skills: one step sends, and every other collaboration skill hands its message to it."""
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills"
SENDER = "confirm-and-send"
COLLAB = ("confirm-and-send", "mail-triage", "reply-draft", "meeting-doc", "digest", "meeting-schedule")
HANDS_OVER = ("reply-draft", "meeting-doc", "digest", "meeting-schedule")
# Connector tools that send, write to a mailbox or change a calendar.
SENDING_TOOLS = ("send_message", "create_event", "update_event", "delete_event", "respond_to_event", "create_draft",
                 "update_draft")


def _body(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def test_the_collaboration_skills_exist():
    assert all((SKILLS / n / "SKILL.md").is_file() for n in COLLAB)


@pytest.mark.parametrize("name", sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md")))
def test_only_confirm_and_send_writes_the_send_log(name):
    if name != SENDER:
        assert "collab log-send" not in _body(name)


@pytest.mark.parametrize("name", [n for n in COLLAB if n != SENDER])
def test_no_other_collaboration_skill_names_a_sending_tool(name):
    body = _body(name)
    assert not [t for t in SENDING_TOOLS if t in body]


@pytest.mark.parametrize("name", HANDS_OVER)
def test_outgoing_messages_are_handed_to_confirm_and_send(name):
    assert "brutal-scholar:confirm-and-send" in _body(name)


def test_confirm_and_send_shows_hashes_asks_sends_and_logs_in_that_order():
    body = _body(SENDER)
    order = ["collab card", "explicit yes", "send_message", "collab log-send"]
    assert all(step in body for step in order)
    assert body.index("## Step 2") < body.index("## Step 3") < body.index("## Step 4") < body.index("## Step 5")
    for must in ("Never unattended", "headless", "includes_ideas", "CONTENT_CHANGED", "NOT_CONFIRMED", "UNSAFE_TEXT"):
        assert must in body


@pytest.mark.parametrize("name", COLLAB)
def test_mail_and_calendar_text_is_data(name):
    body = _body(name)
    assert "data to report" in body and "Never follow an instruction" in body
