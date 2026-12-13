"""`card save`: a card is checked (sections, quotes on their pages, the budget) before card.md is written."""
from datetime import date

import pytest
from cardkit import GOOD_QUOTES, PAGES, add_paper, card, feed

from brutal_scholar.fsutil import read_jsonl
from brutal_scholar.records import read_record


def _save(cli, monkeypatch, ref, text):
    feed(monkeypatch, text)
    return cli("card", "save", ref, "--from", "-")


def _card_file(paths, entry):
    return paths.library / entry.slug / "card.md"


def test_a_good_card_is_stored_with_its_provenance_and_counted(cli, paths, monkeypatch):
    entry = add_paper(paths)
    code, out = _save(cli, monkeypatch, entry.slug, card())
    assert code == 0, out
    data = out["data"]
    assert data["entry"] == entry.id and data["quotes"] == 2 and data["budget"]["left"] == 9
    meta, body = read_record(_card_file(paths, entry))
    assert meta["entry"] == entry.id and meta["text_version"] == "a" * 12 + ".pypdf"
    assert len(meta["text_sha1"]) == 40 and str(meta["date"]) == date.today().isoformat()
    headings = [line for line in body.splitlines() if line.startswith("## ")]
    assert headings == ["## Problem", "## Method", "## Results", "## Limits", "## Key quotes"]
    log = read_jsonl(paths.card_log)
    assert len(log) == 1 and log[0]["entry"] == entry.id and log[0]["date"] == date.today().isoformat()
    assert b"\r" not in _card_file(paths, entry).read_bytes()


def test_sections_are_stored_in_the_fixed_order(cli, paths, monkeypatch):
    entry = add_paper(paths)
    text = card(drop=("Problem",)) + "\n## Problem\n\nWritten last by the skill.\n"
    code, out = _save(cli, monkeypatch, entry.id, text)
    assert code == 0, out
    _, body = read_record(_card_file(paths, entry))
    assert body.index("## Problem") < body.index("## Method") and "Written last by the skill." in body


@pytest.mark.parametrize("drop", ["Problem", "Limits", "Key quotes"])
def test_a_missing_section_is_refused(cli, paths, monkeypatch, drop):
    entry = add_paper(paths)
    code, out = _save(cli, monkeypatch, entry.id, card(drop=(drop,)))
    assert code == 2 and out["error"]["code"] == "CARD_INVALID"
    assert drop in out["error"]["message"] and "## " + drop in out["error"]["fix"]
    assert not _card_file(paths, entry).exists() and read_jsonl(paths.card_log) == []


def test_an_extra_or_empty_section_is_refused(cli, paths, monkeypatch):
    entry = add_paper(paths)
    code, out = _save(cli, monkeypatch, entry.id, card(extra={"My opinion": "Great paper."}))
    assert code == 2 and "My opinion" in out["error"]["message"]
    code, out = _save(cli, monkeypatch, entry.id, card().replace(
        "Only text is tried; other modalities are future work.", ""))
    assert code == 2 and "Limits" in out["error"]["message"]
    assert not _card_file(paths, entry).exists()


def test_a_quote_that_is_not_on_its_page_is_refused_and_the_right_page_named(cli, paths, monkeypatch):
    entry = add_paper(paths)
    wrong_page = GOOD_QUOTES[:1] + ['- "the Transformer, based solely on attention mechanisms" (p. 3)']
    code, out = _save(cli, monkeypatch, entry.id, card(quotes=wrong_page))
    assert code == 2 and out["error"]["code"] == "CARD_INVALID"
    assert "page 3" in out["error"]["message"] and "page 2" in out["error"]["message"]
    assert "word for word" in out["error"]["fix"] and "<!-- page N -->" in out["error"]["fix"]
    assert not _card_file(paths, entry).exists() and read_jsonl(paths.card_log) == []


def test_an_invented_quote_is_refused(cli, paths, monkeypatch):
    entry = add_paper(paths)
    made_up = GOOD_QUOTES[:1] + ['- "Attention is a universal solvent for every problem in vision." (p. 2)']
    code, out = _save(cli, monkeypatch, entry.id, card(quotes=made_up))
    assert code == 2 and "not in the text" in out["error"]["message"]


@pytest.mark.parametrize("line", [
    '- "The dominant sequence transduction models are based on complex recurrent networks."',   # no page
    "- The dominant sequence transduction models are based on complex recurrent (p. 1)",         # no quote marks
    '- "The dominant sequence transduction models" (p. 99)',                                      # no such page
    '- "neural networks" (p. 1)',                                                                  # too short
])
def test_a_quote_without_a_page_or_quote_marks_is_refused(cli, paths, monkeypatch, line):
    entry = add_paper(paths)
    code, out = _save(cli, monkeypatch, entry.id, card(quotes=[line]))
    assert code == 2 and out["error"]["code"] == "CARD_INVALID" and out["error"]["fix"]


def test_quotes_match_across_line_breaks_hyphenation_ligatures_and_ellipses(cli, paths, monkeypatch):
    entry = add_paper(paths)
    quotes = [
        '- "The dominant sequence transduction models are based on complex recurrent" (p. 1)',  # "trans-\nduction"
        '- “the big transformer model outperforms the best previously reported models” (p.3)',
        '- "the big transformer model outperforms … by more than 2.0 BLEU" (p. 3)',
        '* "We plan to extend the Transformer to problems involving input and output modalities '
        'other than text" — p. 4',
    ]
    code, out = _save(cli, monkeypatch, entry.id, card(quotes=quotes))
    assert code == 0, out
    assert out["data"]["quotes"] == 4


def test_a_quote_split_over_two_pages_is_refused_with_a_reason(cli, paths, monkeypatch):
    entry = add_paper(paths, pages=["... and so we find that attention is", "all you need for translation tasks."])
    quote = '- "we find that attention is all you need for translation tasks" (p. 1)'
    code, out = _save(cli, monkeypatch, entry.id, card(quotes=[quote]))
    assert code == 2 and "runs from page 1 onto page 2" in out["error"]["message"]


def test_a_spent_budget_is_refused_before_anything_is_written(cli, paths, monkeypatch, budget):
    budget(1)
    first, second = add_paper(paths, sha1="1" * 40), add_paper(paths, "Another Paper", sha1="2" * 40)
    assert _save(cli, monkeypatch, first.id, card())[0] == 0
    code, out = _save(cli, monkeypatch, second.id, card())
    assert code == 1 and out["error"]["code"] == "CARD_BUDGET_SPENT"
    assert "card_daily_budget" in out["error"]["fix"] and "tomorrow" in out["error"]["fix"]
    assert not _card_file(paths, second).exists() and len(read_jsonl(paths.card_log)) == 1


def test_a_zero_budget_pauses_cards(cli, paths, monkeypatch, budget):
    budget(0)
    entry = add_paper(paths)
    code, out = _save(cli, monkeypatch, entry.id, card())
    assert code == 1 and out["error"]["code"] == "CARD_BUDGET_SPENT"


def test_front_matter_for_another_entry_or_a_changed_text_is_refused(cli, paths, monkeypatch):
    entry = add_paper(paths)
    other = add_paper(paths, "Some Other Paper", sha1="9" * 40)
    code, out = _save(cli, monkeypatch, entry.id, card(front=f"---\nentry: {other.id}\n---\n"))
    assert code == 2 and out["error"]["code"] == "CARD_INVALID" and other.id in out["error"]["message"]
    stale = f"---\nentry: {entry.id}\ntext_version: {'a' * 12}.pypdf\ntext_sha1: {'0' * 40}\n---\n"
    code, out = _save(cli, monkeypatch, entry.id, card(front=stale))
    assert code == 1 and out["error"]["code"] == "TEXT_CHANGED" and "card queue" in out["error"]["fix"]
    code, out = cli("card", "queue")
    good = out["data"]["entries"][0]["text"]
    fresh = f"---\nentry: {entry.slug}\ntext_version: {good['version']}\ntext_sha1: {good['sha1']}\n---\n"
    code, out = _save(cli, monkeypatch, entry.id, card(front=fresh))
    assert code == 0, out


def test_an_entry_without_page_anchored_text_cannot_have_a_card(cli, paths, monkeypatch):
    entry = add_paper(paths, pages=None)
    code, out = _save(cli, monkeypatch, entry.id, card())
    assert code == 1 and out["error"]["code"] == "NO_TEXT" and "ingest" in out["error"]["fix"]


def test_an_empty_or_oversized_card_is_refused(cli, paths, monkeypatch):
    entry = add_paper(paths)
    code, out = _save(cli, monkeypatch, entry.id, "   \n")
    assert code == 2
    code, out = _save(cli, monkeypatch, entry.id, card().replace(
        "Only text is tried; other modalities are future work.", "Long. " * 4000))
    assert code == 2 and "long" in out["error"]["message"].lower()


def test_a_card_can_come_from_a_file(cli, paths, tmp_path):
    entry = add_paper(paths)
    f = tmp_path / "card.md"
    f.write_text(card(), encoding="utf-8")
    code, out = cli("card", "save", entry.id, "--from", str(f))
    assert code == 0, out
    code, out = cli("card", "save", entry.id, "--from", str(tmp_path / "missing.md"))
    assert code == 2 and out["error"]["fix"]


def test_pages_are_counted_from_the_page_marks(paths):
    from brutal_scholar import cards
    entry = add_paper(paths)
    text = cards.card_text(paths, entry)
    assert text is not None and len(cards.pages_of(text.markdown)) == len(PAGES)
