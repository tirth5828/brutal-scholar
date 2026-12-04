"""merge: one entry per work. Nothing the dropped entry knew is lost, and its old name still leads somewhere."""
import os

import pytest

from brutal_scholar.errors import BSError
from brutal_scholar.model import FileRef, Ids

A, B = "a" * 40, "b" * 40


@pytest.fixture
def pair(make, store):
    keep = make("Tracking Zebra Migration with Low-Cost Collars", ids=Ids(doi="10.1000/journal.1"),
                files=[FileRef(path="C:/Papers/zebra.pdf", sha1=A)], body="my notes on the journal version\n",
                projects=["savanna"], ideas=["idea-0001"])
    drop = make("Tracking zebra migration with low cost collars", ids=Ids(doi="10.1000/preprint.9", arxiv="2401.00001"),
                files=[FileRef(path="C:/Downloads/2401.00001v2.pdf", sha1=B, arxiv_version="v2", read=True)],
                body="notes I took on the preprint\n", projects=["Savanna", "collars"], ideas=["idea-0002"],
                abstract="Zebra herds cross the savanna every season.", status="read")
    store.write_text(keep.id, A[:12], "pypdf", "<!-- page 1 -->\njournal text")
    store.write_text(drop.id, B[:12], "pypdf", "<!-- page 1 -->\npreprint text")
    store.write_text(drop.id, B[:12], "arxiv-html", "preprint html text")
    return keep, drop


def test_merge_keeps_files_notes_text_and_links(pair, store, fresh):
    keep, drop = pair
    store.merge(keep.id, drop.id)
    got = fresh().get(keep.id)
    assert [(f.sha1, f.arxiv_version, f.read) for f in got.files] == [(A, None, False), (B, "v2", True)]
    assert "my notes on the journal version" in got.body and "notes I took on the preprint" in got.body
    assert got.body.index("my notes") < got.body.index(f"## Merged from {drop.id}") < got.body.index("notes I took")
    assert got.projects == ["savanna", "collars"] and got.ideas == ["idea-0001", "idea-0002"]
    assert fresh().text_for(keep.id, "arxiv-html").markdown == "preprint html text"
    assert {p.name for p in (fresh().entry_dir(keep.id) / "text").iterdir()} == {
        f"{A[:12]}.pypdf.md", f"{B[:12]}.pypdf.md", f"{B[:12]}.arxiv-html.md"}


def test_merge_keeps_both_dois_and_fills_what_the_kept_entry_lacked(pair, store, fresh):
    keep, drop = pair
    store.merge(keep.id, drop.id)
    got = fresh().get(keep.id)
    assert (got.ids.doi, got.ids.alt_dois, got.ids.arxiv) == ("10.1000/journal.1", ["10.1000/preprint.9"], "2401.00001")
    assert got.abstract == "Zebra herds cross the savanna every season."
    assert got.status == "read"                      # reading is not undone by a merge
    assert got.title == keep.title                   # what the kept entry had stays


def test_merge_keeps_what_a_newer_version_wrote_on_the_dropped_entry(pair, store, fresh, paths):
    keep, drop = pair
    path = paths.library / drop.slug / "entry.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("\nfiles:\n- ", "\ncitation_count: 7\nfiles:\n- annotated: true\n  ", 1),
                    encoding="utf-8", newline="\n")
    store.merge(keep.id, drop.id)
    raw = (paths.library / keep.slug / "entry.md").read_text(encoding="utf-8")
    assert "citation_count: 7" in raw and "annotated: true" in raw


def test_merge_leaves_a_redirect_and_get_follows_it(pair, store, fresh, paths):
    keep, drop = pair
    store.merge(keep.id, drop.id)
    again = fresh()
    assert again.get(drop.id).id == keep.id
    assert again.get(drop.slug).id == keep.id
    tomb = again.get_raw(drop.id)
    assert (tomb.id, tomb.merged_into, tomb.files) == (drop.id, keep.id, [])
    assert os.listdir(paths.library / drop.slug) == ["entry.md"]


def test_iter_entries_skips_tombstones_unless_asked(pair, store, fresh):
    keep, drop = pair
    store.merge(keep.id, drop.id)
    assert [e.id for e in fresh().iter_entries()] == [keep.id]
    assert {e.id for e in fresh().iter_entries(include_merged=True)} == {keep.id, drop.id}


def test_merging_twice_changes_nothing(pair, store, fresh, paths):
    keep, drop = pair
    store.merge(keep.id, drop.id)
    path = paths.library / keep.slug / "entry.md"
    before = path.read_bytes()
    again = fresh().merge(keep.id, drop.id)
    assert again.id == keep.id and path.read_bytes() == before
    assert fresh().merge(keep.id, keep.id).id == keep.id


def test_a_chain_of_merges_ends_at_the_survivor(pair, make, store, fresh):
    keep, drop = pair
    third = make("Zebra Collars: The Extended Technical Report", files=[FileRef(path="C:/Papers/report.pdf", sha1="c" * 40)])
    store.merge(keep.id, drop.id)
    store.merge(third.id, keep.id)
    got = fresh().get(drop.id)
    assert got.id == third.id
    assert {f.sha1 for f in got.files} == {A, B, "c" * 40}


def test_a_merge_cut_short_is_finished_by_running_it_again(pair, store, fresh, monkeypatch):
    keep, drop = pair
    with monkeypatch.context() as m:
        m.setattr(store, "_move_contents", lambda src, dst: ["a held file"])
        with pytest.raises(BSError) as exc:
            store.merge(keep.id, drop.id)
    assert exc.value.code == "MERGE_INCOMPLETE" and exc.value.fix

    fresh().merge(keep.id, drop.id)
    got = fresh().get(drop.id)
    assert got.id == keep.id and len(got.files) == 2
    assert got.body.count("notes I took on the preprint") == 1
    assert fresh().text_for(keep.id, "arxiv-html") is not None


def test_text_is_written_to_the_survivor_after_a_merge(pair, store, fresh):
    keep, drop = pair
    store.merge(keep.id, drop.id)
    store.write_text(drop.id, B[:12], "docling", "better text")
    store.attach_file(drop.id, FileRef(path="C:/Papers/third-copy.pdf", sha1=B))
    assert fresh().text_for(keep.id, "docling").markdown == "better text"
    assert len(fresh().get(keep.id).files) == 3
    with pytest.raises(BSError) as exc:
        stale = drop
        store.update(stale)                          # a copy of the dropped entry from before the merge
    assert exc.value.code == "ENTRY_MERGED"
