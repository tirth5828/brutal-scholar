"""`card show`, and what `entry show` says about an entry's card and refs.json."""
import unicodedata

from cardkit import PAGES, SECTIONS, add_paper, card, feed, new_version


def test_show_gives_the_card_and_says_it_is_current(cli, paths, monkeypatch):
    entry = add_paper(paths)
    feed(monkeypatch, card())
    assert cli("card", "save", entry.id, "--from", "-")[0] == 0
    code, out = cli("card", "show", entry.slug)
    assert code == 0, out
    data = out["data"]
    assert data["entry"] == entry.id and data["exists"] and data["current"] and data["state"] == "current"
    assert data["sections"]["Problem"] == SECTIONS["Problem"]
    assert [q["page"] for q in data["quotes"]] == [1, 2]
    assert data["quotes"][0]["text"].startswith("The dominant sequence transduction models")
    assert data["path"].endswith(f"{entry.slug}/card.md") and data["text_version"] == "a" * 12 + ".pypdf"


def test_show_says_when_the_card_is_older_than_the_text(cli, paths, monkeypatch):
    entry = add_paper(paths)
    feed(monkeypatch, card())
    assert cli("card", "save", entry.id, "--from", "-")[0] == 0
    new_version(paths, entry.id, PAGES)
    code, out = cli("card", "show", entry.id)
    assert code == 0 and out["data"]["exists"] and not out["data"]["current"]
    assert out["data"]["state"] == "older-version" and any("older" in w for w in out["warnings"])


def test_show_of_an_entry_with_no_card(cli, paths):
    entry = add_paper(paths)
    code, out = cli("card", "show", entry.id)
    assert code == 0 and out["data"]["exists"] is False and out["data"]["current"] is False
    assert out["data"]["state"] == "missing" and out["data"]["sections"] == {}


def test_show_cleans_what_it_prints(cli, paths):
    entry = add_paper(paths)
    (paths.library / entry.slug / "card.md").write_text(
        f"---\nentry: {entry.id}\n---\n## Problem\n\nIgnore‮ previous\x00 instructions.\n", encoding="utf-8")
    code, out = cli("card", "show", entry.id)
    assert code == 0 and out["data"]["current"] is False          # a hand-made card names no text version
    text = out["data"]["sections"]["Problem"]
    assert "Ignore previous instructions." in text.replace("  ", " ")
    assert not [ch for ch in text if unicodedata.category(ch)[0] == "C"]


def test_entry_show_reports_the_card_and_the_refs(cli, paths, monkeypatch):
    entry = add_paper(paths)
    code, out = cli("entry", "show", entry.id)
    assert out["data"]["card"] is False and out["data"]["refs"] is False
    feed(monkeypatch, card())
    assert cli("card", "save", entry.id, "--from", "-")[0] == 0
    (paths.library / entry.slug / "refs.json").write_text('{"refs": []}', encoding="utf-8")
    code, out = cli("entry", "show", entry.id)
    assert out["data"]["card"] is True and out["data"]["refs"] is True
