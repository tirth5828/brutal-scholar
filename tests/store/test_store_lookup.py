"""Finding entries: by id or slug, across runs, when the files moved under us, and without rereading the library."""
import shutil

import pytest

from brutal_scholar import store as store_module
from brutal_scholar.errors import BSError, NotFound
from brutal_scholar.model import Entry


def test_get_by_id_and_by_slug(make, fresh):
    entry = make()
    assert fresh().get(entry.id).title == entry.title
    assert fresh().get(entry.slug).id == entry.id
    assert fresh().get(entry.slug.upper()).slug == entry.slug       # Windows folder names ignore case


@pytest.mark.parametrize("ref", ["e-doesnotexist", "", "..", "../library", "C:/Windows", "a\\b", "nul"])
def test_an_unknown_reference_is_not_found(make, store, ref):
    make()
    with pytest.raises(NotFound) as exc:
        store.get(ref)
    assert exc.value.fix


def test_an_entry_made_by_another_run_is_found(make, store, fresh):
    make("The First Paper About Zebra Herds")
    ours = fresh()
    ours.get_raw(next(ours.iter_entries()).id)                      # our map is loaded now
    theirs = store.create(Entry(title="The Second Paper About Quantum Noise"))
    assert ours.get(theirs.id).title == theirs.title
    assert ours.get(theirs.slug).id == theirs.id


def test_the_id_map_is_only_a_cache(make, fresh, paths):
    entry = make()
    shutil.rmtree(paths.cache)
    assert fresh().get(entry.id).slug == entry.slug


def test_the_id_map_cannot_point_outside_the_library(make, fresh, paths):
    make()
    outside = paths.root / "outside"
    outside.mkdir()
    (outside / "entry.md").write_text("---\nid: e-planted\ntitle: Not In The Library\n---\n", encoding="utf-8")
    with open(paths.cache / "library-map.jsonl", "a", encoding="utf-8") as fh:
        fh.write('{"id": "e-planted", "slug": "../outside"}\n')
    with pytest.raises(NotFound):
        fresh().get("e-planted")


def test_a_folder_the_researcher_renamed_is_found_under_its_new_name(make, fresh, paths):
    entry = make()
    (paths.library / entry.slug).rename(paths.library / "zebra-collars")
    got = fresh().get(entry.id)
    assert got.slug == "zebra-collars"
    assert fresh().get("zebra-collars").id == entry.id
    with pytest.raises(NotFound):
        fresh().get(entry.slug)


def test_a_deleted_entry_is_not_found(make, fresh, paths):
    entry = make()
    shutil.rmtree(paths.library / entry.slug)
    with pytest.raises(NotFound):
        fresh().get(entry.id)


@pytest.mark.parametrize("entry_id", ["123", "null", "~", "true", "a: b", "it's", "e-1 #x"])
def test_an_id_that_yaml_would_read_as_something_else_is_still_found(store, fresh, paths, entry_id):
    store.create(Entry(id=entry_id, title="A Paper With An Awkward Identifier"))
    shutil.rmtree(paths.cache)                                       # so the id is read back from the file
    assert fresh().get(entry_id).id == entry_id


def test_an_id_is_used_once(make, store):
    entry = make()
    with pytest.raises(BSError) as exc:
        store.create(Entry(id=entry.id, title="Another Paper Entirely About Sourdough"))
    assert exc.value.code == "ENTRY_EXISTS"


def test_get_reads_one_file_however_large_the_library(make, fresh, monkeypatch):
    entries = [make(f"Paper number {i} about a different topic") for i in range(30)]
    again = fresh()
    reads = []
    real_read = store_module.read_text
    monkeypatch.setattr(store_module, "read_text", lambda p: (reads.append(p), real_read(p))[1])
    assert again.get(entries[17].id).title == entries[17].title
    assert [p.name for p in reads] == ["library-map.jsonl", "entry.md"]


def test_iter_entries_gives_every_entry_in_slug_order(make, fresh):
    made = [make("Zebra Herds Follow The Rain"), make("Aardvark Burrows In Dry Soil"), make("Moth Flight At Night Time")]
    got = list(fresh().iter_entries())
    assert [e.slug for e in got] == sorted(e.slug for e in made)
    assert {e.id for e in got} == {e.id for e in made}
