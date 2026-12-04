"""entry.md on disk: the body is the researcher's, unknown keys survive, a failed write changes nothing."""
import json
import os

import pytest
import yaml

from brutal_scholar.model import Author, Entry, FileRef, Ids

BODIES = [
    "",
    "one line",
    "ends with a newline\n",
    "ends with three\n\n\n",
    "\n\nstarts with blank lines",
    "a rule inside\n\n---\n\nand text after it\n",
    "---\n",
    "---\nlooks: like front matter\n---\nbut is the body\n",
    "## 2026-12-04\n\nNaïve Bayes — 日本語 ✓\n",
    "   leading spaces and a tab\t\n",
]


def _front_matter(path):
    text = path.read_text(encoding="utf-8")
    return yaml.safe_load(text.split("\n---\n", 1)[0][4:])


def _broken_replace(src, dst):
    raise OSError("the disk went away")


@pytest.mark.parametrize("body", BODIES)
def test_the_body_comes_back_byte_for_byte(make, fresh, body):
    entry = make(body=body)
    assert fresh().get(entry.id).body == body


@pytest.mark.parametrize("body", BODIES)
def test_the_body_survives_a_rewrite(make, store, fresh, body):
    entry = make(body=body)
    store.set_status(entry.id, "read")
    assert fresh().get(entry.id).body == body


def test_the_body_is_on_disk_exactly_as_written(make, paths):
    entry = make(body="line one\n\n---\n\nline two\n\n")
    raw = (paths.library / entry.slug / "entry.md").read_bytes()
    assert raw.endswith(b"\n---\n\nline one\n\n---\n\nline two\n\n")
    assert b"\r" not in raw                                  # LF line ends, on Windows too


def test_every_field_round_trips(store, fresh):
    entry = store.create(Entry(
        title="A: title with \"quotes\", a #hash and a\nline break", kind="own-paper", kind_confirmed=True,
        ids=Ids(doi="10.1000/abc", alt_dois=["10.1000/old"], arxiv="1706.03762", acl="2024.acl-long.12", openalex="W1"),
        authors=[Author(name="Łukasz Kaiser", orcid="0000-0001"), Author(name="null")], venue="NeurIPS", year=2017,
        abstract="First line.\n---\nA line of dashes above, and odd characters: \x00 \x07 \u200b \U0001F600",
        status="skimmed", projects=["attention"], ideas=["idea-0042"],
        files=[FileRef(path="C:/Papers/a b.pdf", sha1="f" * 40, size=10, mtime_ns=5, pages=9, arxiv_version="v5", read=True)],
        provenance={"title": "pdf-largest-font"}, resolve_state="resolved", touched="2026-12-01T00:00:00+00:00"))
    again = fresh().get(entry.id)
    assert again == entry


def test_text_that_utf8_cannot_hold_is_replaced_not_fatal(store, fresh):
    entry = store.create(Entry(title="A Title From A Broken PDF", abstract="half a pair: \ud83d", body="notes \udfff\n"))
    got = fresh().get(entry.id)
    assert (got.abstract, got.body) == ("half a pair: \ufffd", "notes \ufffd\n")


def test_keys_from_a_newer_version_are_kept_on_rewrite(make, store, paths):
    entry = make(files=[FileRef(path="C:/Papers/z.pdf", sha1="a" * 40)])
    path = paths.library / entry.slug / "entry.md"
    meta = _front_matter(path)
    meta["citation_count"] = 7
    meta["reading_plan"] = {"due": "2027-01-01", "steps": ["skim", "read"]}
    meta["ids"]["pmid"] = "123456"
    meta["files"][0]["annotated"] = True
    meta["authors"][0]["affiliation"] = "Example University"
    path.write_text("---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\nmy notes\n", encoding="utf-8", newline="\n")

    store.set_status(entry.id, "read")
    store.add_note(entry.id, "a note written by this version")

    meta = _front_matter(path)
    assert meta["status"] == "read"
    assert meta["citation_count"] == 7
    assert meta["reading_plan"] == {"due": "2027-01-01", "steps": ["skim", "read"]}
    assert meta["ids"]["pmid"] == "123456"
    assert meta["files"][0]["annotated"] is True
    assert meta["authors"][0]["affiliation"] == "Example University"


def test_a_failed_write_leaves_the_old_file(make, store, paths, monkeypatch):
    entry = make(body="notes I must not lose\n")
    path = paths.library / entry.slug / "entry.md"
    before = path.read_bytes()
    entry.title = "A new title"
    with monkeypatch.context() as m:
        m.setattr(os, "replace", _broken_replace)
        with pytest.raises(OSError):
            store.update(entry)
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir()] == ["entry.md"]      # no temp file left behind


def test_a_failed_create_leaves_no_half_made_entry(store, paths, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(os, "replace", _broken_replace)
        with pytest.raises(OSError):
            store.create(Entry(title="Never Written Down Anywhere"))
    assert list(paths.library.iterdir()) == []
    assert list(store.iter_entries()) == []


def test_an_update_that_changes_nothing_writes_nothing(make, store, paths):
    entry = make()
    path = paths.library / entry.slug / "entry.md"
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    again = store.update(store.get(entry.id))
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert again.updated == entry.updated


def test_a_hand_edited_file_still_loads(make, store, fresh, paths):
    entry = make()
    path = paths.library / entry.slug / "entry.md"
    path.write_bytes(("\ufeff---\r\nid: " + entry.id + "\r\ntitle: Edited in Notepad\r\nyear: '2019'\r\n"
                      "created: 2026-12-04T10:00:00+00:00\r\nprojects:\r\n---\r\nNotes with Windows line ends\r\n"
                      ).encode("utf-8"))
    got = fresh().get(entry.id)
    assert (got.title, got.year, got.projects) == ("Edited in Notepad", 2019, [])
    assert got.body == "Notes with Windows line ends\n"
    json.dumps(got.view())                                  # an unquoted timestamp must not break the output


def test_an_unreadable_entry_is_skipped_and_named(make, store, fresh, paths):
    good, bad = make("A Readable Entry About Zebras"), make("A Broken Entry About Quanta")
    (paths.library / bad.slug / "entry.md").write_text("no front matter here", encoding="utf-8")
    again = fresh()
    assert [e.id for e in again.iter_entries()] == [good.id]
    assert again.skipped == [bad.slug]
