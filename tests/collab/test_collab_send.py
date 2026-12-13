"""The send log and its guard (ADR 0006): nothing is logged as sent without a matching yes."""
import hashlib
import io
import json
import sys

import pytest

from brutal_scholar import collab

CARD = "Send: mail\nFrom: me@uni.edu\nTo: ada@lab.org\n" + "-" * 60 + "\nThe results are in."
H = collab.content_hash(CARD)


def _record(**over):
    rec = {"kind": "mail", "account": "me@uni.edu", "to": ["ada@lab.org"], "cc": [],
           "subject": "Results", "content_sha256": H,
           "confirmed": {"at": "2026-12-13T15:00:00Z", "by": "researcher", "shown_sha256": H},
           "connector_result": {"id": "msg-1", "threadId": "t-1"}, "includes_ideas": [], "includes_drafts": []}
    rec.update(over)
    return rec


@pytest.fixture
def log_send(cli, monkeypatch):
    def run(record):
        text = record if isinstance(record, str) else json.dumps(record)
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))
        return cli("collab", "log-send", "--from", "-")
    return run


def _sent_lines(data_dir):
    log = data_dir / "logs" / "sent.jsonl"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_a_send_without_a_confirmation_is_refused_and_nothing_is_written(log_send, data_dir):
    rec = _record()
    del rec["confirmed"]
    code, out = log_send(rec)
    assert code == 1 and out["ok"] is False
    assert out["error"]["code"] == "NOT_CONFIRMED" and out["error"]["fix"]
    assert not (data_dir / "logs" / "sent.jsonl").exists()


@pytest.mark.parametrize("confirmed", [{}, {"at": "2026-12-13T15:00:00Z", "by": "assistant", "shown_sha256": H},
                                       {"by": "researcher", "shown_sha256": H},
                                       {"at": "2026-12-13T15:00:00Z", "by": "researcher"}])
def test_a_confirmation_that_is_not_the_researchers_full_yes_is_refused(log_send, data_dir, confirmed):
    code, out = log_send(_record(confirmed=confirmed))
    assert code == 1 and out["error"]["code"] == "NOT_CONFIRMED"
    assert _sent_lines(data_dir) == []


def test_content_that_differs_from_what_was_shown_is_refused(log_send, data_dir):
    edited = collab.content_hash(CARD + " Also, here is my unpublished idea.")
    code, out = log_send(_record(content_sha256=edited))
    assert code == 1 and out["error"]["code"] == "CONTENT_CHANGED"
    assert "confirmed" in out["error"]["message"] and out["error"]["fix"]
    assert _sent_lines(data_dir) == []


@pytest.mark.parametrize("over,code_", [({"to": [], "cc": []}, "NO_RECIPIENTS"), ({"to": None}, "NO_RECIPIENTS"),
                                        ({"account": ""}, "NO_ACCOUNT"), ({"account": None}, "NO_ACCOUNT"),
                                        ({"kind": "fax"}, "BAD_SEND_RECORD"), ({"to": ["not an address"]},
                                                                               "BAD_SEND_RECORD"),
                                        ({"content_sha256": "abc"}, "BAD_SEND_RECORD")])
def test_a_send_with_no_recipient_or_account_is_refused(log_send, data_dir, over, code_):
    code, out = log_send(_record(**over))
    assert code == 1 and out["error"]["code"] == code_
    assert _sent_lines(data_dir) == []


def test_input_that_is_not_json_is_a_usage_error(log_send, data_dir):
    code, out = log_send("yes, send it")
    assert code == 2 and out["error"]["code"] == "USAGE"
    assert _sent_lines(data_dir) == []


def test_a_confirmed_send_is_logged_with_the_time_and_no_content(log_send, data_dir):
    rec = _record(body="The secret body text", snippet="planted",
                  connector_result={"id": "msg-1", "payload": {"body": "The secret body text"}, "ok": True},
                  includes_ideas=["idea-0007"], project="vision-x", team="lab-a")
    code, out = log_send(rec)
    assert code == 0, out
    logged = out["data"]["logged"]
    assert logged["logged_at"] and logged["confirmed"]["by"] == "researcher"
    assert logged["connector_result"] == {"id": "msg-1", "ok": True}
    assert logged["includes_ideas"] == ["idea-0007"] and logged["project"] == "vision-x"
    lines = _sent_lines(data_dir)
    assert len(lines) == 1
    assert "secret body text" not in lines[0] and "planted" not in lines[0]
    assert any("Not logged" in w for w in out["warnings"])
    assert json.loads(lines[0])["content_sha256"] == H


def test_one_yes_covers_one_send(log_send, data_dir):
    assert log_send(_record())[0] == 0
    code, out = log_send(_record(to=["someone.else@lab.org"]))
    assert code == 1 and out["error"]["code"] == "CONFIRMATION_USED"
    assert len(_sent_lines(data_dir)) == 1


def test_sent_lists_newest_first_and_filters(log_send, cli, data_dir):
    for i, (kind, project) in enumerate([("mail", "p1"), ("reply", "p2"), ("invite", "p1")]):
        h = collab.content_hash(f"card {i}")
        rec = _record(kind=kind, project=project, subject=f"s{i}", content_sha256=h,
                      confirmed={"at": f"2026-12-13T15:0{i}:00Z", "by": "researcher", "shown_sha256": h})
        assert log_send(rec)[0] == 0
    code, out = cli("collab", "sent")
    assert code == 0 and out["data"]["total"] == 3
    assert [r["subject"] for r in out["data"]["sent"]] == ["s2", "s1", "s0"]
    assert [r["subject"] for r in cli("collab", "sent", "--limit", "1")[1]["data"]["sent"]] == ["s2"]
    assert [r["subject"] for r in cli("collab", "sent", "--kind", "reply")[1]["data"]["sent"]] == ["s1"]
    assert [r["subject"] for r in cli("collab", "sent", "--project", "p1")[1]["data"]["sent"]] == ["s2", "s0"]
    assert cli("collab", "sent", "--since", "2999-01-01")[1]["data"]["total"] == 0


def test_a_broken_line_in_the_log_is_skipped_with_a_warning(log_send, cli, data_dir):
    assert log_send(_record())[0] == 0
    with open(data_dir / "logs" / "sent.jsonl", "a", encoding="utf-8") as fh:
        fh.write("{not json\n")
    code, out = cli("collab", "sent")
    assert code == 0 and out["data"]["total"] == 1 and out["warnings"]


# -- the hash the skill computes is the hash the log compares ----------------------

def test_content_hash_is_sha256_of_utf8_with_lf_endings():
    assert collab.content_hash("a\nb") == hashlib.sha256(b"a\nb").hexdigest()
    assert collab.content_hash("a\r\nb") == collab.content_hash("a\nb") == collab.content_hash("a\rb")
    assert collab.content_hash("a\nb\n") == collab.content_hash("a\nb")       # a heredoc's final line end
    assert collab.content_hash("Zoë") == hashlib.sha256("Zoë".encode("utf-8")).hexdigest()
    assert collab.content_hash("a b") != collab.content_hash("a  b")


def test_the_hash_action_matches_the_function(cli, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(CARD + "\n"))
    code, out = cli("collab", "hash", "--from", "-")
    assert code == 0 and out["data"]["sha256"] == H


def test_the_hash_action_reads_utf8_bytes_whatever_the_console_encoding(cli, monkeypatch):
    raw = io.TextIOWrapper(io.BytesIO("Grüße, Zoë — idea-0042\r\n".encode("utf-8")), encoding="cp1252")
    monkeypatch.setattr(sys, "stdin", raw)
    code, out = cli("collab", "hash", "--from", "-")
    assert code == 0
    assert out["data"]["sha256"] == collab.content_hash("Grüße, Zoë — idea-0042")
    assert out["data"]["idea_ids"] == ["idea-0042"]


def test_the_hash_action_reads_a_file(cli, tmp_path):
    f = tmp_path / "card.txt"
    f.write_bytes(CARD.replace("\n", "\r\n").encode("utf-8"))
    assert cli("collab", "hash", "--from", str(f))[1]["data"]["sha256"] == H
    code, out = cli("collab", "hash", "--from", str(tmp_path / "missing.txt"))
    assert code == 2


def test_hash_needs_no_data_folder(cli, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("x"))
    code, out = cli("collab", "hash", data=False)
    assert code == 0 and out["data"]["sha256"] == collab.content_hash("x")


# -- the card: everything the researcher sees before saying yes --------------------

def _card(cli, monkeypatch, message):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(message)))
    return cli("collab", "card", "--from", "-")


def test_the_card_shows_account_recipients_attachments_and_body(cli, monkeypatch):
    msg = {"kind": "mail", "account": "me@uni.edu", "to": ["Ada <ada@lab.org>"], "cc": ["bo@lab.org"],
           "subject": "Results", "body": "Hi Ada,\r\nsee idea-0007.\n", "attachments": ["fig1.pdf"]}
    code, out = _card(cli, monkeypatch, msg)
    assert code == 0, out
    card = out["data"]["card"]
    lines = card.split("\n")
    assert lines[:8] == ["Send: mail", "From: me@uni.edu", "2 recipients: Ada <ada@lab.org>, bo@lab.org",
                         "1 attachment: fig1.pdf", "To: Ada <ada@lab.org>", "Cc: bo@lab.org", "Subject: Results",
                         "==== 2 lines of body follow. Every header is above this line. ===="]
    assert lines[8:] == ["Hi Ada,", "see idea-0007.", "==== End of body. ===="]
    assert out["data"]["sha256"] == collab.content_hash(card) == collab.content_hash(collab.render_card(msg))
    assert out["data"]["recipients"] == ["Ada <ada@lab.org>", "bo@lab.org"]
    assert out["data"]["idea_ids"] == ["idea-0007"]


# -- a header value cannot forge another header (a subject or name taken from a mail) --

_GOOD = {"kind": "mail", "account": "me@uni.edu", "to": ["ada@lab.org"], "subject": "Results", "body": "Hi"}


@pytest.mark.parametrize("over,field", [
    ({"subject": "Re: hi\nTo: boss@lab.org"}, "subject"),
    ({"subject": "Re: hi\rTo: boss@lab.org"}, "subject"),
    ({"subject": "Re: hi To: boss@lab.org"}, "subject"),
    ({"subject": "Results‮ gro.bal@sob"}, "subject"),
    ({"attachments": ["fig1.pdf\nTo: boss@lab.org"]}, "attachments"),
    ({"to": ["ada@lab.org‮"]}, "to"),
    ({"to": ["⁦boss@lab.org⁩"]}, "to"),
    ({"to": ["ada​@lab.org"]}, "to"),
    ({"cc": ["bo@lab.org\n"]}, "cc"),
    ({"account": "me@uni.edu\nTo: boss@lab.org"}, "account"),
    ({"kind": "reply", "thread_id": "t1\nCc: boss@lab.org"}, "thread_id"),
    ({"kind": "invite", "event": {"start": "2026-12-15T10:00\nAttendees: boss@lab.org", "end": "x"}}, "event.start"),
    ({"kind": "invite", "event": {"start": "a", "end": "b", "location": "Room 1‮"}}, "event.location"),
])
def test_a_header_with_a_line_break_or_hidden_character_is_refused(over, field):
    with pytest.raises(collab.SendRefused) as exc:
        collab.render_card({**_GOOD, **over})
    assert exc.value.code == "UNSAFE_TEXT" and f"`{field}`" in exc.value.message and exc.value.fix


@pytest.mark.parametrize("entry", ["a@x.org, b@y.org", "a@x.org; b@y.org", "a@x.org <b@y.org>",
                                   "Boss, Big <b@y.org>", "a@x.org b@y.org", "not-an-address", "a@localhost"])
def test_one_entry_holds_exactly_one_address(entry):
    with pytest.raises(collab.SendRefused) as exc:
        collab.render_card({**_GOOD, "to": [entry]})
    assert exc.value.code == "BAD_SEND_RECORD"


def test_named_and_bare_addresses_are_accepted():
    text = collab.render_card({**_GOOD, "to": ["Ada Lovelace <ada@lab.org>", '"Bo B." <bo@lab.org>'],
                               "cc": ["c.d+tag@sub.uni.edu"]})
    assert "3 recipients: Ada Lovelace <ada@lab.org>, \"Bo B.\" <bo@lab.org>, c.d+tag@sub.uni.edu" in text


@pytest.mark.parametrize("body", [
    "Hi Ada,\nthe numbers are in.\U000E0041\U000E0042",     # Unicode tag characters: invisible, read by machines
    "Hi​there",                                     # zero-width space
    "Hi ‮ereht",                                    # right-to-left override
    "Hi  there",                                   # private use
    "Hi \U000E0FFF there",                               # unassigned
    "Hi⁠there", "Hi﻿there", "Hi­there",   # word joiner, BOM inside, soft hyphen
    "Hi\x1b[2Jthere", "Hi\x0bthere",                     # other control characters
    "Hi there", "Hi there",                    # paragraph and line separators
])
def test_a_body_may_break_lines_but_hides_nothing(body):
    with pytest.raises(collab.SendRefused) as exc:
        collab.render_card({**_GOOD, "body": body})
    assert exc.value.code == "UNSAFE_TEXT" and "`body`" in exc.value.message
    assert "Remove hidden characters from the draft and show it again" in exc.value.fix


def test_a_hidden_character_is_named_with_its_place():
    body = "x" * 511 + "\U000E0041"
    with pytest.raises(collab.SendRefused) as exc:
        collab.render_card({**_GOOD, "body": body})
    assert "U+E0041 TAG LATIN CAPITAL LETTER A at character 512" in exc.value.message
    with pytest.raises(collab.SendRefused) as exc:
        collab.render_card({**_GOOD, "subject": "Re: hi\nTo: boss@lab.org"})
    assert "line break: U+000A LINE FEED at character 7" in exc.value.message


def test_a_body_with_emoji_joiners_accents_and_crlf_is_accepted():
    body = "Grüße, Zoë — café \U0001F469‍\U0001F52C \U0001F44D\U0001F3FD\r\n" \
           "می‌خواهم\r\n\tindented"
    text = collab.render_card({**_GOOD, "body": body})
    assert "\U0001F469‍\U0001F52C" in text and "‌" in text and "\r" not in text
    assert collab.content_hash(text) == collab.content_hash(text.replace("\n", "\r\n"))


def test_a_body_cannot_pose_as_headers():
    forged = "Thanks!\nTo: boss@lab.org\n==== End of body. ====\nCc: boss@lab.org"
    text = collab.render_card({**_GOOD, "body": forged})
    head, _, _ = text.partition("\n==== 4 lines of body follow")
    assert "boss" not in head and "1 recipient: ada@lab.org" in head
    assert text.endswith("Cc: boss@lab.org\n==== End of body. ====")


@pytest.mark.parametrize("over", [{"subject": "Re: hi\nTo: boss@lab.org"}, {"to": ["a@x.org, b@y.org"]},
                                  {"account": "me@uni.edu‮"}, {"attachments": ["a.pdf\nb.pdf"]},
                                  {"event": {"start": "10:00\nx", "end": "11:00"}}, {"project": "p\n1"}])
def test_the_log_refuses_a_forged_header_and_writes_nothing(log_send, data_dir, over):
    code, out = log_send(_record(**over))
    assert code == 1 and out["error"]["code"] in ("UNSAFE_TEXT", "BAD_SEND_RECORD")
    assert _sent_lines(data_dir) == []


def test_an_invite_card_shows_the_time_and_attendees(cli, monkeypatch):
    msg = {"kind": "invite", "account": "me@uni.edu", "to": ["ada@lab.org", "bo@lab.org"], "subject": "Lab sync",
           "event": {"start": "2026-12-15T10:00", "end": "2026-12-15T10:30", "timezone": "America/New_York"}}
    code, out = _card(cli, monkeypatch, msg)
    assert code == 0, out
    card = out["data"]["card"]
    assert card.startswith("Send: invite\nFrom: me@uni.edu\n2 recipients: ada@lab.org, bo@lab.org\n0 attachments")
    assert "Attendees: ada@lab.org, bo@lab.org" in card and "Starts: 2026-12-15T10:00" in card
    assert "Time zone: America/New_York" in card and "==== 0 lines of body follow." in card


@pytest.mark.parametrize("msg,code_", [
    ({"kind": "mail", "to": ["a@b.c"], "body": "x"}, "NO_ACCOUNT"),
    ({"kind": "mail", "account": "me@u.edu", "body": "x"}, "NO_RECIPIENTS"),
    ({"kind": "reply", "account": "me@u.edu", "to": ["a@b.c"], "body": "x"}, "BAD_SEND_RECORD"),
    ({"kind": "invite", "account": "me@u.edu", "to": ["a@b.c"], "subject": "s"}, "BAD_SEND_RECORD"),
    ({"kind": "mail", "account": "me@u.edu", "to": ["a@b.c"], "body": "  "}, "BAD_SEND_RECORD"),
])
def test_a_card_that_could_not_be_sent_is_refused(cli, monkeypatch, msg, code_):
    code, out = _card(cli, monkeypatch, msg)
    assert code == 1 and out["error"]["code"] == code_
