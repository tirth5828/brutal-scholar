"""A full pass over the library uses a snapshot of parsed entries, and never trusts it over the files."""
import os
import shutil
import time

import pytest

from brutal_scholar import store as store_module
from brutal_scholar.model import FileRef, Ids


@pytest.fixture
def settled(paths):
    """Make every entry.md look an hour old, as files in a real library are."""
    def _settle():
        old = time.time() - 3600
        for folder in paths.library.iterdir():
            os.utime(folder / "entry.md", (old, old))
    return _settle


@pytest.fixture
def library(make, settled):
    made = [make(f"Paper number {i:02d} about a different topic", ids=Ids(doi=f"10.1000/{i}"), body=f"notes {i}\n",
                 files=[FileRef(path=f"C:/Papers/{i}.pdf", sha1=f"{i:040x}")]) for i in range(20)]
    settled()
    return made


@pytest.fixture
def entry_reads(monkeypatch):
    """The entry.md files opened from here on."""
    reads = []
    real_read = store_module.read_text
    monkeypatch.setattr(store_module, "read_text",
                        lambda p: (reads.append(p) if p.name == "entry.md" else None, real_read(p))[1])
    return reads


def test_a_second_pass_opens_no_entry_file_and_gives_the_same_entries(library, fresh, entry_reads):
    first = list(fresh().iter_entries())
    assert len(entry_reads) == 20
    del entry_reads[:]
    second = list(fresh().iter_entries())
    assert entry_reads == []
    assert second == first and [e.id for e in second] == [e.id for e in library]


def test_a_changed_entry_is_read_from_its_file_again(library, store, fresh, paths, entry_reads):
    list(fresh().iter_entries())
    store.set_status(library[3].id, "read")                                   # changed by the command
    hand = paths.library / library[7].slug / "entry.md"                       # and one changed by hand
    hand.write_text(hand.read_text(encoding="utf-8").replace("notes 7", "notes 7, corrected"), encoding="utf-8", newline="\n")
    del entry_reads[:]
    got = {e.id: e for e in fresh().iter_entries()}
    assert got[library[3].id].status == "read"
    assert got[library[7].id].body == "notes 7, corrected\n"
    assert sorted(p.parent.name for p in entry_reads) == sorted([library[3].slug, library[7].slug])


def test_a_file_written_a_moment_ago_is_not_trusted_to_stay_as_it_is(library, make, fresh, paths, entry_reads):
    young = make("A Paper Added Only A Moment Ago")
    list(fresh().iter_entries())
    del entry_reads[:]
    list(fresh().iter_entries())
    assert [p.parent.name for p in entry_reads] == [young.slug]


def test_what_a_caller_does_to_an_entry_never_reaches_the_snapshot(library, fresh):
    for _ in range(2):                       # once while the snapshot is made, once while it is read
        for entry in fresh().iter_entries():
            entry.title = "changed in memory, never saved"
            entry.projects.append("leaked")
            entry.ids.alt_dois.append("10.1000/leaked")
    for entry in fresh().iter_entries():
        assert entry.title.startswith("Paper number") and entry.projects == [] and entry.ids.alt_dois == []


def test_a_removed_or_merged_entry_leaves_the_pass(library, store, fresh, paths):
    list(fresh().iter_entries())
    shutil.rmtree(paths.library / library[0].slug)
    store.merge(library[1].id, library[2].id)
    assert [e.id for e in fresh().iter_entries()] == [e.id for e in library if e not in (library[0], library[2])]


def test_the_snapshot_is_only_a_cache(library, fresh, paths):
    with_snapshot = [list(fresh().iter_entries()), list(fresh().iter_entries())][1]
    shutil.rmtree(paths.cache)
    assert list(fresh().iter_entries()) == with_snapshot
    (paths.cache / "entries.jsonl").write_text("not a snapshot\n\x00garbage", encoding="utf-8")
    assert list(fresh().iter_entries()) == with_snapshot
