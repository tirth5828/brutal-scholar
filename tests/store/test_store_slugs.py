"""Slugs: ASCII, short, safe as a Windows folder name, unique without regard to case, and stable."""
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
