"""Slugs: ASCII, short, safe as a Windows folder name, unique without regard to case, and stable."""
import json
import os
import re
from pathlib import Path

import pytest

from brutal_scholar.model import Author, Entry
from brutal_scholar.store import SLUG_MAX, slugify

RESERVED = ["con", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9"]


def _entry(title, author=None, year=None):
    return Entry(title=title, authors=[Author(name=author)] if author else [], year=year)


@pytest.mark.parametrize("title, author, year, slug", [
    ("Attention Is All You Need", "Ashish Vaswani", 2017, "2017-vaswani-attention-is-all-you-need"),
    ("Attention Is All You Need", "Vaswani, Ashish", 2017, "2017-vaswani-attention-is-all-you-need"),
    ("Attention Is All You Need", None, None, "attention-is-all-you-need"),
    ("Über naïve Schätzer: a ‘study’", "Łukasz Müller", 2020, "2020-muller-uber-naive-schatzer-a-study"),
    ("BERT: Pre-training of Deep Bidirectional Transformers", "J. Devlin", 2019,
     "2019-devlin-bert-pre-training-of-deep"),
    ("Only the first five words of a long title are used", None, None, "only-the-first-five-words"),
    ("", None, None, "untitled"),
    ("", "Ada Example", 2024, "2024-example-untitled"),
    ("日本語のタイトル", None, 2021, "2021-untitled"),
    ("../../etc/passwd", None, None, "etc-passwd"),
    ("a/b\\c:d*e?f", None, None, "a-b-c-d-e"),
])
def test_slug_table(title, author, year, slug):
    assert slugify(_entry(title, author, year)) == slug


@pytest.mark.parametrize("title", [
    "Supercalifragilisticexpialidocious " * 4,
    "x" * 200,
    "Internationalisation and Characterisation of Electroencephalographic Phenomenology",
])
def test_a_slug_is_short_ascii_and_tidy(title):
    slug = slugify(_entry(title, "Bartholomew Featherstonehaugh-Cholmondeley", 2024))
    assert 0 < len(slug) <= SLUG_MAX
    assert slug.isascii() and slug == slug.lower()
    assert not slug.startswith("-") and not slug.endswith("-") and "--" not in slug


@pytest.mark.parametrize("name", RESERVED)
def test_a_slug_is_never_a_windows_reserved_name(name):
    assert slugify(_entry(name.upper())) not in RESERVED


def test_two_entries_never_share_a_folder_whatever_the_case(store, paths):
    (paths.library / "2024-Example-Deep-Learning-For-Cats").mkdir()     # as another tool or a hand rename left it
    first = store.create(Entry(title="Deep Learning for Cats", authors=[Author(name="Ada Example")], year=2024))
    second = store.create(Entry(title="Deep Learning for Cats", authors=[Author(name="Ada Example")], year=2024))
    assert first.slug == "2024-example-deep-learning-for-cats-2"
    assert second.slug == "2024-example-deep-learning-for-cats-3"
    assert len({p.name.casefold() for p in paths.library.iterdir()}) == 3


def test_a_numbered_slug_still_fits(store):
    slugs = [store.create(Entry(title="x" * 60)).slug for _ in range(12)]
    assert slugs[0] == "x" * SLUG_MAX and slugs[11] == "x" * (SLUG_MAX - 3) + "-12"
    assert len(set(slugs)) == 12
    assert all(len(s) <= SLUG_MAX for s in slugs)


def test_a_slug_does_not_change_when_the_title_does(make, store, fresh):
    entry = make("Untitled Scan From The Printer Tray")
    entry.title = "Error Mitigation for Shallow Quantum Circuits"
    store.update(entry)
    assert fresh().get(entry.id).slug == entry.slug == "2024-example-untitled-scan-from-the-printer"


# -- a slug never ends in a one- or two-letter piece of a cut or garbled word -----------------------

MANIFEST = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "demo" / "manifest.json"


def _last_title_word_is_whole(slug, entry):
    """The slug's last piece is a whole title word of three letters or more, or the slug has no title word."""
    last = slug.rsplit("-", 1)[-1]
    words = re.findall(r"[a-z0-9]+", entry.title.lower())
    return len(last) >= 3 or last not in words


@pytest.mark.parametrize("title, author, slug", [
    # What page 1 of the demo's RandLoRA and Self-RAG PDFs gives: their small-caps titles come out as the
    # full-size capitals only, and the title line is read as the first author.
    ("RA: F", "RANDLORA FULL-RANK PARAMETER-EFFICIENT", "efficient-untitled"),      # was efficient-ra-f
    (": L , G -R", "SELF-RAG LEARNING", "learning-untitled"),                       # was learning-l-g-r
])
def test_a_title_of_extraction_fragments_counts_as_untitled(title, author, slug):
    assert slugify(_entry(title, author)) == slug


@pytest.mark.parametrize("title, author, year, slug", [
    ("False Friends or Cognates? A Cross-lingual Semantic Ambiguity Evaluation", "Iago Abuín", 2026,
     "2026-abuin-false-friends-or-cognates"),                                        # was ...-cognates-a
    ("Towards Verifiable Generation: A Benchmark for Knowledge-aware Language Model Attribution", "Xinze Li", 2023,
     "2023-li-towards-verifiable-generation"),                                       # was ...-generation-a
    ("Synchronous Faithfulness Monitoring for Trustworthy RAG", "Di Wu", 2024,
     "2024-wu-synchronous-faithfulness-monitoring-for"),                             # a short family name stays
    ("RA: F", "Di Wu", 2024, "2024-wu-untitled"),
    ("RA: F", None, 2025, "2025-untitled"),
])
def test_a_short_last_title_word_is_dropped(title, author, year, slug):
    assert slugify(_entry(title, author, year)) == slug


def test_the_demo_manifest_titles_give_tidy_slugs():
    papers = json.loads(MANIFEST.read_text(encoding="utf-8"))["papers"]
    assert len(papers) >= 20
    for paper in papers:
        entry = _entry(paper["title"], (paper.get("authors") or [None])[0], paper.get("year"))
        slug = slugify(entry)
        assert 0 < len(slug) <= SLUG_MAX and _last_title_word_is_whole(slug, entry), (paper["title"], slug)


def test_a_title_of_only_short_words_keeps_them_when_nothing_longer_is_there():
    assert slugify(_entry("a/b\\c:d*e?f")) == "a-b-c-d-e"
    assert slugify(_entry("RA: F")) == "ra-f"


@pytest.mark.parametrize("title, author, year, slug", [
    ("Pneumonoultramicroscopicsilicovolcanoconiosis" * 3, None, None,
     ("Pneumonoultramicroscopicsilicovolcanoconiosis" * 3).lower()[:SLUG_MAX]),
    ("Pneumonoultramicroscopicsilicovolcanoconiosis", "Ada Example", 2024, "2024-example"),
])
def test_a_long_single_word_is_cut_to_fit_or_left_out(title, author, year, slug):
    assert slugify(_entry(title, author, year)) == slug


def test_a_numbered_slug_drops_a_short_piece_of_the_cut_word(store):
    title = "x" * 44 + " abc"                                   # the slug is exactly SLUG_MAX long
    slugs = [store.create(Entry(title=title)).slug for _ in range(3)]
    assert slugs[0] == "x" * 44 + "-abc"
    assert slugs[1] == "x" * 44 + "-2" and slugs[2] == "x" * 44 + "-3"   # not xxx-a-2
    base = "z" * 43 + "-abcd"                    # SLUG_MAX long: "-2" would leave z...-ab, "-10" z...-a
    first = store.create(Entry(title=base.replace("-", " "))).slug
    numbered = [store.create(Entry(title=base.replace("-", " "))).slug for _ in range(9)]
    assert first == base and numbered[0] == "z" * 43 + "-2" and numbered[-1] == "z" * 43 + "-10"
    assert all(len(s) <= SLUG_MAX and not re.search(r"-[a-z]{1,2}-[0-9]+$", s) for s in numbered)


def test_existing_entries_keep_their_folder_names(store, paths, fresh):
    """Slugs are folder names: an entry made under the old rule keeps its folder after this change."""
    entry = store.create(Entry(title="RA: F", authors=[Author(name="RANDLORA FULL-RANK PARAMETER-EFFICIENT")]))
    old = paths.library / "efficient-ra-f"
    os.replace(paths.library / entry.slug, old)
    text = (old / "entry.md").read_text(encoding="utf-8").replace(f"slug: {entry.slug}", "slug: efficient-ra-f")
    (old / "entry.md").write_text(text, encoding="utf-8", newline="\n")
    again = fresh()
    got = again.get(entry.id)
    assert got.slug == "efficient-ra-f" and (paths.library / "efficient-ra-f" / "entry.md").is_file()
    got.title = "RandLoRA: Full-rank parameter-efficient fine-tuning of large models"
    again.update(got)
    assert fresh().get(entry.id).slug == "efficient-ra-f"
    assert sorted(p.name for p in paths.library.iterdir() if p.is_dir()) == ["efficient-ra-f"]
