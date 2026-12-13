"""`card queue` and `card budget`: which entries need a card, most useful first, within the day's budget."""
import json
from datetime import date, timedelta

from cardkit import PAGES, add_paper, card, feed, new_version

from brutal_scholar.fsutil import append_jsonl


def _slugs(out):
    return [e["slug"] for e in out["data"]["entries"]]


def test_own_papers_and_drafts_come_first_then_the_rest_by_recency(cli, paths):
    old = add_paper(paths, "An Old Reference About Zebras", sha1="1" * 40, created="2025-01-01T00:00:00+00:00")
    new = add_paper(paths, "A New Reference About Zebras", sha1="2" * 40, created="2026-12-01T00:00:00+00:00")
    used = add_paper(paths, "A Reference Opened Yesterday", sha1="3" * 40, created="2024-01-01T00:00:00+00:00",
                     touched="2026-12-12T09:00:00+00:00")
    mine = add_paper(paths, "My Own Paper On Zebra Herds", kind="own-paper", sha1="4" * 40,
                     created="2020-01-01T00:00:00+00:00")
    draft = add_paper(paths, "My Draft On Zebra Collars", kind="draft", confirmed=False, sha1="5" * 40,
                      created="2019-01-01T00:00:00+00:00")
    guess = add_paper(paths, "Perhaps Mine, Awaiting A Yes", kind="own-paper", confirmed=False, sha1="6" * 40,
                      created="2026-12-10T00:00:00+00:00")
    code, out = cli("card", "queue")
    assert code == 0, out
    # Drafts and confirmed own papers, then an own paper known by a name match only, then the rest.
    assert _slugs(out) == [mine.slug, draft.slug, guess.slug, used.slug, new.slug, old.slug]
    assert out["data"]["waiting"] == 6
    first = out["data"]["entries"][0]
    assert first["id"] == mine.id and first["kind"] == "own-paper" and first["reason"] == "no-card"
    assert first["title"] == "My Own Paper On Zebra Herds"
    assert first["text"]["version"] == "4" * 12 + ".pypdf" and first["text"]["pages"] == len(PAGES)
    assert first["text"]["path"].endswith(f"{mine.slug}/text/{'4' * 12}.pypdf.md")
    assert len(first["text"]["sha1"]) == 40


def test_n_caps_the_list_but_not_the_count(cli, paths):
    for i in range(4):
        add_paper(paths, f"Reference Number {i} On Zebras", sha1=str(i) * 40)
    code, out = cli("card", "queue", "-n", "2")
    assert code == 0 and len(out["data"]["entries"]) == 2 and out["data"]["waiting"] == 4


def test_entries_without_page_anchored_text_are_not_queued(cli, paths):
    add_paper(paths, "No Text Was Extracted From This One", pages=None, sha1="1" * 40)
    add_paper(paths, "Only Arxiv Html Text Without Pages", parser="arxiv-html", sha1="2" * 40)
    with_text = add_paper(paths, "This One Has Its Pages", sha1="3" * 40)
    code, out = cli("card", "queue")
    assert _slugs(out) == [with_text.slug]


def test_quarantined_entries_are_skipped(cli, paths):
    held = add_paper(paths, "A Paper Whose File Is In Quarantine", sha1="1" * 40)
    fine = add_paper(paths, "A Paper Nobody Doubts", sha1="2" * 40)
    append_jsonl(paths.quarantine, {"path": held.files[0].path, "sha1": None, "guess": "unsure", "reasons": []})
    code, out = cli("card", "queue")
    assert _slugs(out) == [fine.slug]


def test_a_current_card_leaves_the_queue_and_a_new_version_brings_it_back(cli, paths, monkeypatch):
    entry = add_paper(paths)
    feed(monkeypatch, card())
    assert cli("card", "save", entry.id, "--from", "-")[0] == 0
    code, out = cli("card", "queue")
    assert out["data"]["entries"] == [] and out["data"]["waiting"] == 0
    new_version(paths, entry.id, PAGES + ["Appendix\nMore results on more language pairs."])
    code, out = cli("card", "queue")
    assert _slugs(out) == [entry.slug] and out["data"]["entries"][0]["reason"] == "older-version"
    assert out["data"]["entries"][0]["text"]["version"] == "b" * 12 + ".pypdf"


def test_the_budget_counts_todays_saves_only(cli, paths, budget):
    budget(3)
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    for day in (yesterday, yesterday, today):
        append_jsonl(paths.card_log, {"date": day, "entry": "e-1"})
    code, out = cli("card", "budget")
    assert code == 0 and out["data"] == {"date": today, "daily": 3, "used": 1, "left": 2}
    code, out = cli("card", "queue")
    assert out["data"]["budget"]["left"] == 2


def test_the_budget_never_goes_below_zero_and_survives_a_torn_log(cli, paths, budget):
    budget(1)
    today = date.today().isoformat()
    paths.card_log.parent.mkdir(parents=True, exist_ok=True)
    with open(paths.card_log, "w", encoding="utf-8", newline="\n") as fh:
        for _ in range(3):
            fh.write(json.dumps({"date": today, "entry": "e-1"}) + "\n")
        fh.write('{"date": "' + today)                     # a run killed in the middle of a write
    code, out = cli("card", "budget")
    assert code == 0 and out["data"]["used"] == 3 and out["data"]["left"] == 0


def test_the_same_version_extracted_again_differently_needs_a_new_card(cli, paths, monkeypatch):
    from brutal_scholar.store import Store
    from brutal_scholar.text import pages_to_markdown
    entry = add_paper(paths)
    feed(monkeypatch, card())
    assert cli("card", "save", entry.id, "--from", "-")[0] == 0
    Store(paths).write_text(entry.id, "a" * 12, "pypdf", pages_to_markdown(PAGES[:3] + ["A cleaner page four."]))
    code, out = cli("card", "queue")
    assert [e["reason"] for e in out["data"]["entries"]] == ["text-changed"]
    code, out = cli("card", "show", entry.id)
    assert out["data"]["state"] == "text-changed" and out["warnings"]
