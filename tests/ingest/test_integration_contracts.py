"""The shared-contract additions made at integration: fsutil, paths, model, config, store, index."""
import json
import os
import time
import unicodedata
from datetime import timedelta

import pytest

from brutal_scholar import contracts, embed, fsutil
from brutal_scholar import store as store_mod
from brutal_scholar.config import Config, load_config, save_config
from brutal_scholar.errors import BSError, NotFound
from brutal_scholar.index import Index, IndexSyncReport
from brutal_scholar.model import Author, Entry, FileRef, Ids, Match, OpenAccess, Resolved, SyncReport, shown_path
from brutal_scholar.paths import DataPaths
from brutal_scholar.resolve import apply_resolved
from brutal_scholar.store import Store


@pytest.fixture
def store(paths):
    paths.ensure()
    return Store(paths)


# -- fsutil -----------------------------------------------------------------------------------
def test_write_text_atomic_removes_its_temp_file_whatever_stops_the_replace(tmp_path, monkeypatch):
    target = tmp_path / "a" / "file.txt"
    fsutil.write_text_atomic(target, "old\n")

    def refuse(src, dst):
        raise OSError(28, "No space left on device")              # not a PermissionError: no retry, straight out

    def interrupt(src, dst):
        raise KeyboardInterrupt()
    for failing, error in ((refuse, OSError), (interrupt, KeyboardInterrupt)):
        with monkeypatch.context() as m:
            m.setattr(os, "replace", failing)
            with pytest.raises(error):
                fsutil.write_text_atomic(target, "new\n")
        assert target.read_text(encoding="utf-8") == "old\n"
        assert [p.name for p in target.parent.iterdir()] == ["file.txt"]


def test_write_text_atomic_still_retries_a_held_file(tmp_path, monkeypatch):
    target, real, tries = tmp_path / "file.txt", os.replace, []

    def held_twice(src, dst):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("held by a scanner")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", held_twice)
    fsutil.write_text_atomic(target, "text\n")
    assert len(tries) == 3 and target.read_text(encoding="utf-8") == "text\n"


def test_remove_and_remove_tree(tmp_path, monkeypatch):
    f = tmp_path / "x.txt"
    f.write_text("x", encoding="utf-8")
    assert fsutil.remove(f) is True and not f.exists()
    assert fsutil.remove(f) is False                               # a missing file is fine
    f.write_text("x", encoding="utf-8")
    real, tries = os.unlink, []

    def held_once(path, *a, **k):
        tries.append(1)
        if len(tries) == 1:
            raise PermissionError("held")
        return real(path, *a, **k)
    with monkeypatch.context() as m:
        m.setattr(os, "unlink", held_once)
        assert fsutil.remove(f) is True and len(tries) == 2

    tree = tmp_path / "tree"
    (tree / "deep" / "er").mkdir(parents=True)
    (tree / "deep" / "er" / "file.md").write_text("x", encoding="utf-8")
    assert fsutil.remove_tree(tree) is True and not tree.exists()
    assert fsutil.remove_tree(tree) is True                         # nothing there: nothing left of it


def test_create_exclusive(tmp_path):
    f = tmp_path / "state" / "a.lock"
    assert fsutil.create_exclusive(f, "first\n") is True
    assert fsutil.create_exclusive(f, "second\n") is False
    assert f.read_bytes() == b"first\n"


# -- paths ------------------------------------------------------------------------------------
def test_new_paths(tmp_path):
    p = DataPaths(tmp_path)
    assert p.ingest_lock == tmp_path / "state" / "ingest.lock"
    assert p.library_map == tmp_path / ".cache" / "library-map.jsonl"
    assert p.entries_cache == tmp_path / ".cache" / "entries.jsonl"


def test_store_and_ingest_use_the_named_paths(paths, store):
    from brutal_scholar.ingest import lock_file
    assert store._map_file == paths.library_map and store._snapshot_file == paths.entries_cache
    assert lock_file(paths) == paths.ingest_lock


# -- model ------------------------------------------------------------------------------------
def test_sync_report_carries_what_the_index_reports():
    r = SyncReport()
    assert (r.updated, r.embedded, r.reused, r.warnings) == (0, 0, 0, [])
    assert IndexSyncReport is SyncReport and SyncReport().warnings is not r.warnings
    assert Match("e-1", "doi").score == 1.0


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_summary_and_view_clean_every_field():
    bad = "\x00\x07\x1b\u200b\u202e\u2066"
    entry = Entry(id="e-1" + bad, slug="slug" + bad, kind="reference", title="A Title" + bad,
                  title_source="pdf" + bad, authors=[Author(name="Ada" + bad)], venue="Venue" + bad,
                  ids=Ids(doi="10.1000/abc" + bad + "def", alt_dois=["10.1000/x" + bad], arxiv="2401.01234" + bad),
                  projects=["sav" + bad + "anna"], ideas=["idea-0042" + bad], status="read",
                  oa=OpenAccess(is_oa=True, license="cc-by" + bad, url="https://example.org/a" + bad + "b " + "x" * 600),
                  files=[FileRef(path="C:/My  Papers/zebra" + bad + "fdp.exe", sha1="a" * 40 + bad, arxiv_version="v2" + bad,
                                 origin="user")],
                  provenance={"title" + bad: "pdf" + bad}, resolve_state="resolved", created="2026-12-04" + bad,
                  body="notes" + bad)
    for shown in (entry.view(), entry.summary()):
        assert [(s, ch) for s in _strings(shown) for ch in s if unicodedata.category(ch)[0] == "C"] == []
    view = entry.view()
    assert view["ids"] == {"doi": "10.1000/abc def", "alt_dois": ["10.1000/x"], "arxiv": "2401.01234"}
    assert view["projects"] == ["sav anna"] and view["ideas"] == ["idea-0042"]
    assert view["files"][0]["path"] == "C:/My  Papers/zebrafdp.exe"          # still the path: its spaces are kept
    assert view["files"][0]["sha1"] == "a" * 40 and view["files"][0]["arxiv_version"] == "v2"
    assert view["oa"]["is_oa"] is True and view["oa"]["license"] == "cc-by" and len(view["oa"]["url"]) <= 300
    assert entry.summary()["ids"] == view["ids"] and entry.summary()["projects"] == ["sav anna"]


def test_shown_path_keeps_spaces_and_caps_the_length():
    assert shown_path("C:/a  b/c .pdf") == "C:/a  b/c .pdf"
    assert shown_path("C:/x\u202e\x00y.pdf") == "C:/xy.pdf" and len(shown_path("C:/" + "d" * 900)) == 400
    assert shown_path(None) == ""


def test_the_entry_command_prints_only_cleaned_fields(cli, store):
    entry = store.create(Entry(title="T", projects=["p\u200bq"], ideas=["idea-1\x1b"],
                               ids=Ids(doi="10.1/a\u200bb"), oa=OpenAccess(url="https://x\u202e.org"),
                               files=[FileRef(path="C:/My  Papers/a\u202eb.pdf", sha1="b" * 40)]))
    for argv in (("entry", "show", entry.id), ("entry", "list")):
        code, out = cli(*argv)
        assert code == 0
        assert [(s, ch) for s in _strings(out["data"]) for ch in s if unicodedata.category(ch)[0] == "C"] == []
    assert cli("entry", "show", entry.id)[1]["data"]["files"][0]["path"] == "C:/My  Papers/ab.pdf"


# -- config and the embedder's threads -----------------------------------------------------------
def test_embed_threads_round_trips_and_is_settable(cli, paths):
    paths.ensure()
    assert Config().embed_threads is None and load_config(paths).embed_threads is None
    assert cli("config", "set", "embed_threads", "4")[1]["data"] == {"set": {"embed_threads": 4}}
    assert load_config(paths).embed_threads == 4
    assert cli("config", "set", "embed_threads", "none")[1]["data"] == {"set": {"embed_threads": None}}
    code, out = cli("config", "set", "embed_threads", "lots")
    assert code == 2 and out["error"]["code"] == "USAGE"
    assert Config.from_dict({"embed_threads": 2, "unknown": 1}).embed_threads == 2


def test_threads_come_from_the_argument_then_the_env_then_the_config(monkeypatch):
    monkeypatch.delenv(embed.THREADS_ENV, raising=False)
    assert embed.threads_setting() is None and embed.threads_setting(None, 3) == 3
    assert embed.threads_setting(2, 3) == 2 and embed.threads_setting(None, 0) is None
    monkeypatch.setenv(embed.THREADS_ENV, "6")
    assert embed.threads_setting(None, 3) == 6 and embed.threads_setting(2, 3) == 2


def test_the_index_hands_the_configured_threads_to_the_embedder(paths, store, monkeypatch):
    save_config(paths, Config(embed_threads=3))
    seen = {}

    def fake_get_embedder(threads=None, configured_threads=None):
        seen.update(threads=threads, configured=configured_threads)
        return embed.FakeEmbedder()
    monkeypatch.setattr(embed, "get_embedder", fake_get_embedder)
    assert Index(paths, store).embedder.fingerprint and seen == {"threads": None, "configured": 3}


# -- store: hand edits, detach, delete -------------------------------------------------------------
def test_a_hand_edit_writes_provenance_user_and_the_resolver_leaves_such_fields(store):
    entry = store.create(Entry(title="A Title Typed By Hand", provenance={"title": "user"}))
    assert store.set_status(entry.id, "read").provenance["status"] == "user"
    assert store.add_project(entry.id, "savanna").provenance["projects"] == "user"
    assert store.set_kind(entry.id, "own-paper").provenance["kind"] == "user"
    assert store.set_field(entry.id, "project", "-savanna").provenance["projects"] == "user"
    got = apply_resolved(store.get(entry.id), Resolved(state="resolved", title="The Source's Title", venue="A Venue",
                                                       sources={"title": "openalex", "venue": "openalex"}))
    assert got.title == "A Title Typed By Hand" and got.venue == "A Venue"


def _with_files(store):
    a, b = "a" * 40, "b" * 40
    entry = store.create(Entry(title="Two Versions And A Copy", files=[
        FileRef(path="C:/p/draft.pdf", sha1=a, missing=True), FileRef(path="C:/p/draft.pdf", sha1=b),
        FileRef(path="C:/q/Copy.pdf", sha1=b)]))
    for sha1 in (a, b):
        store.write_text(entry.id, sha1[:12], "pypdf", f"text of {sha1[:4]}")
        store.write_text(entry.id, sha1[:12], "arxiv-html", f"html of {sha1[:4]}")
    return entry, a, b


def test_detach_file_drops_the_record_and_its_text(store, paths):
    entry, a, b = _with_files(store)
    text = paths.entry_dir(entry.slug) / "text"
    got = store.detach_file(entry.id, a)
    assert [(f.path, f.sha1) for f in got.files] == [("C:/p/draft.pdf", b), ("C:/q/Copy.pdf", b)]
    assert sorted(p.name for p in text.iterdir()) == [f"{b[:12]}.arxiv-html.md", f"{b[:12]}.pypdf.md"]
    got = store.detach_file(entry.id, "c:\\Q\\copy.pdf")             # by path, any spelling of it
    assert [f.path for f in got.files] == ["C:/p/draft.pdf"]
    assert len(list(text.iterdir())) == 2                              # the same bytes are still recorded at the other path
    got = store.detach_file(entry.id, b)
    assert got.files == [] and not text.exists() and store.get(entry.id).files == []
    with pytest.raises(NotFound):
        store.detach_file(entry.id, b)


def test_detach_by_path_takes_every_version_recorded_at_it(store):
    entry, a, b = _with_files(store)
    got = store.detach_file(entry.id, "C:/p/draft.pdf")
    assert [(f.path, f.sha1) for f in got.files] == [("C:/q/Copy.pdf", b)]


def _settled(paths, *entries):
    """Back-date the entries' entry.md by an hour, so `iter_entries` keeps them in the snapshot.

    A file whose timestamp is not older than now by more than RACY_NS is left out of the snapshot,
    since it could change again without its timestamp moving. On Windows, time.time_ns() ticks every
    15.6 ms, so a file written a moment ago often carries exactly now's timestamp: setting RACY_NS
    to 0 still left such a file out, about half the time.
    """
    past = time.time() - 3600
    for entry in entries:
        os.utime(paths.library / entry.slug / "entry.md", (past, past))


def test_delete_removes_the_folder_and_the_cache_lines(store, paths, monkeypatch):
    monkeypatch.setattr(store_mod, "SNAPSHOT_BATCH", 1)
    keep = store.create(Entry(title="A Paper That Stays In The Library"))
    gone = store.create(Entry(title="Zanzibar Letter To Remove", abstract="private words qwertyuiop"))
    store.write_text(gone.id, "c" * 12, "pypdf", "private text")
    _settled(paths, keep, gone)
    list(store.iter_entries())                                         # writes the snapshot and the id map
    assert "qwertyuiop" in paths.entries_cache.read_text(encoding="utf-8")
    assert gone.id in paths.library_map.read_text(encoding="utf-8")

    store.delete(gone.id)
    assert not paths.entry_dir(gone.slug).exists()
    assert "qwertyuiop" not in paths.entries_cache.read_text(encoding="utf-8")
    assert gone.id not in paths.library_map.read_text(encoding="utf-8")
    assert [e.id for e in store.iter_entries()] == [keep.id] and [e.id for e in Store(paths).iter_entries()] == [keep.id]
    with pytest.raises(NotFound):
        store.get(gone.id)
    with pytest.raises(NotFound):
        store.delete(gone.id)
    again = store.create(Entry(title="Zanzibar Letter To Remove"))     # the slug is free again
    assert again.slug == gone.slug


def test_delete_refuses_an_entry_others_redirect_to_unless_forced(store, paths):
    keep = store.create(Entry(title="The Journal Version Of The Zebra Paper"))
    drop = store.create(Entry(title="The Preprint Version Of The Zebra Paper"))
    store.merge(keep.id, drop.id)
    with pytest.raises(BSError) as err:
        store.delete(keep.id)
    assert err.value.code == "ENTRY_HAS_REDIRECTS" and paths.entry_dir(keep.slug).exists()
    store.delete(keep.id, force=True)
    assert not paths.entry_dir(keep.slug).exists() and not paths.entry_dir(drop.slug).exists()
    assert list(Store(paths).iter_entries(include_merged=True)) == []


def test_detach_file_takes_the_entry_out_of_the_snapshot_cache(store, paths, monkeypatch):
    monkeypatch.setattr(store_mod, "SNAPSHOT_BATCH", 1)
    entry = store.create(Entry(title="A Paper With A Private File", abstract="cut from the file: qwertyuiop",
                               files=[FileRef(path="C:/p/a.pdf", sha1="d" * 40)]))
    _settled(paths, entry)
    list(store.iter_entries())
    assert "qwertyuiop" in paths.entries_cache.read_text(encoding="utf-8")
    entry = store.detach_file(entry.id, "d" * 40)
    entry.abstract = None
    store.update(entry)
    assert "qwertyuiop" not in paths.entries_cache.read_text(encoding="utf-8")


# -- index: text deleted for privacy leaves the disk ----------------------------------------------
def _files_holding(root, text):
    needle = text.encode("utf-8")
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and needle in p.read_bytes())


def test_purge_deleted_takes_deleted_rows_off_the_disk(store, paths):
    kept = [store.create(Entry(title=f"A Study Of Topic Number {i} In Depth",
                               abstract=f"Topic {i} is studied here in detail with experiments. " * 6)) for i in range(12)]
    secret = store.create(Entry(title="A Letter About Private Matters",
                                abstract="PRIVATE-MARKER-7731 river otters and nothing else. " * 6))
    index = Index(paths, store)
    assert index.sync().added == 13 and _files_holding(paths.index, "PRIVATE-MARKER-7731")

    store.delete(secret.id)
    report = Index(paths, store).sync()
    assert report.removed == 1
    # A sync only marks the rows deleted: the text is still in the table's files.
    assert _files_holding(paths.index, "PRIVATE-MARKER-7731")
    assert Index(paths, store).purge_deleted() is True
    assert _files_holding(paths.index, "PRIVATE-MARKER-7731") == []

    after = Index(paths, store)
    status = after.status()
    assert (status["rows"], status["fresh"], status["keyword_index"]) == (12, True, True)
    assert after.search("Number 7 Depth", k=1, mode="exact")[0].entry_id == kept[7].id
    assert after.search("topic studied in detail with experiments", k=3)       # vector search still answers
    assert Index(paths, store).sync().unchanged == 12


def test_purge_deleted_by_entry_needs_no_model_and_no_sync(store, paths, monkeypatch):
    stays = store.create(Entry(title="A Paper That Stays", abstract="An abstract that stays in the index. " * 8))
    secret = store.create(Entry(title="A Letter About Private Matters",
                                abstract="PRIVATE-MARKER-7731 river otters and nothing else. " * 6))
    Index(paths, store).sync()

    def no_model(*a, **k):
        raise BSError("The embedding model is not on this machine.", "pull it", code="MODEL_MISSING")
    with monkeypatch.context() as m:
        m.setattr(embed, "get_embedder", no_model)
        assert Index(paths, store).purge_deleted([secret.id]) is True
    assert _files_holding(paths.index, "PRIVATE-MARKER-7731") == []
    index = Index(paths, store)
    assert index.status()["rows"] == 1 and index.search("a paper that stays", k=5)[0].entry_id == stays.id
    assert Index(paths, store).sync().added == 1                       # the entry still exists: its rows come back


def test_purge_deleted_with_no_index_is_a_no_op(store, paths):
    assert Index(paths, store).purge_deleted(["e-none"]) is True and not (paths.index / "lance").exists()


def test_the_optimize_call_purge_relies_on_is_still_in_lancedb():
    """If lancedb renames these, purge_deleted returns False instead of purging: fail here first."""
    import inspect

    from lancedb.table import CompactionOptions, LanceTable
    params = inspect.signature(LanceTable.optimize).parameters
    assert {"cleanup_older_than", "delete_unverified", "compaction_options"} <= set(params)
    assert {"materialize_deletions", "materialize_deletions_threshold"} <= set(CompactionOptions.__annotations__)
    assert timedelta(0) == timedelta()


# -- the contract list ----------------------------------------------------------------------------
@pytest.mark.parametrize("name", [
    "get_raw", "delete(id, force=False)", "detach_file", "set_field", "set_status", "set_kind", "add_project",
    "remove_project", "add_note", "iter_entries(include_merged=False)", "remove(entry_id)", "refresh()", "similar",
    "sync(progress=None, dry_run=False)", "purge_deleted", "limit, rescan, deep_text", "treat_as_not_paper",
    "reconsider", "journal.py", "rules.py", "remove_tree", "create_exclusive", "ingest_lock", "library_map",
    "entries_cache"])
def test_the_contract_list_names_what_exists(name):
    assert name in contracts.__doc__


def test_every_function_the_contract_list_names_exists():
    from brutal_scholar import fsutil as f
    from brutal_scholar import identity, index, ingest, journal, rules, scan
    for owner, names in ((Store, "get get_raw iter_entries entry_dir create update attach_file detach_file merge delete "
                                 "set_field set_status set_kind add_project remove_project add_note write_text text_for "
                                 "best_text"),
                         (identity.IdentityIndex, "find add remove refresh"),
                         (index.Index, "sync status search similar drop purge_deleted"),
                         (ingest, "ingest status list_quarantine list_skipped forget_skipped answer_quarantine"),
                         (journal, "Journal PathList RunLock"),
                         (rules, "load_rules save_rules add_rule remove_rule skips says_paper says_not_paper "
                                 "wants_reconsider pattern_for"),
                         (scan, "iter_candidates probe_pdf effective_verdict load_rules Rules census in_latex_project"),
                         (f, "read_text write_text_atomic read_json write_json_atomic append_jsonl read_jsonl remove "
                             "remove_tree create_exclusive")):
        missing = [n for n in names.split() if not hasattr(owner, n)]
        assert missing == [], (owner, missing)
    assert json.dumps(sorted(scan.RULE_KEYS)) == json.dumps(sorted(rules.KEYS))
