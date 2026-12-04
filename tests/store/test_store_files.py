"""attach_file: one record per copy of the paper, and a record is marked missing only when its path changed bytes."""
from brutal_scholar.model import FileRef

A, B = "a" * 40, "b" * 40


def test_attaching_the_same_file_again_updates_its_record(make, store, fresh):
    entry = make(files=[FileRef(path="C:/Papers/zebra.pdf", sha1=A, size=100, mtime_ns=1)])
    store.attach_file(entry.id, FileRef(path="c:\\papers\\ZEBRA.pdf", sha1=A, size=100, mtime_ns=2, pages=12))
    files = fresh().get(entry.id).files
    assert len(files) == 1
    assert (files[0].mtime_ns, files[0].pages, files[0].missing) == (2, 12, False)


def test_reattaching_keeps_what_the_researcher_marked(make, store, fresh):
    entry = make(files=[FileRef(path="C:/Papers/zebra.pdf", sha1=A, pages=12, arxiv_version="v2", read=True, cited=True)])
    store.attach_file(entry.id, FileRef(path="C:/Papers/zebra.pdf", sha1=A, mtime_ns=9))
    (only,) = fresh().get(entry.id).files
    assert (only.read, only.cited, only.pages, only.arxiv_version, only.mtime_ns) == (True, True, 12, "v2", 9)


def test_new_bytes_at_a_known_path_are_a_new_record_and_the_old_one_goes_missing(make, store, fresh):
    entry = make(files=[FileRef(path="C:/Papers/zebra.pdf", sha1=A)])
    store.attach_file(entry.id, FileRef(path="C:/Papers/zebra.pdf", sha1=B))
    old, new = fresh().get(entry.id).files
    assert (old.sha1, old.missing) == (A, True)
    assert (new.sha1, new.missing) == (B, False)


def test_the_same_bytes_somewhere_else_leave_the_first_copy_alone(make, store, fresh):
    entry = make(files=[FileRef(path="C:/Papers/zebra.pdf", sha1=A)])
    store.attach_file(entry.id, FileRef(path="D:/Backup/zebra.pdf", sha1=A))
    files = fresh().get(entry.id).files
    assert [(f.path, f.missing) for f in files] == [("C:/Papers/zebra.pdf", False), ("D:/Backup/zebra.pdf", False)]


def test_a_file_changed_back_is_found_again(make, store, fresh):
    entry = make(files=[FileRef(path="C:/Papers/zebra.pdf", sha1=A)])
    store.attach_file(entry.id, FileRef(path="C:/Papers/zebra.pdf", sha1=B))
    store.attach_file(entry.id, FileRef(path="C:/Papers/zebra.pdf", sha1=A))
    files = fresh().get(entry.id).files
    assert sorted((f.sha1, f.missing) for f in files) == [(A, False), (B, True)]
