"""`Index.sync()` is the only write path: idempotent, crash-safe, and rebuilt when the model or recipe changes."""
import json
import shutil
from collections import Counter

import pytest
from idxkit import LONG, CountingEmbedder, words

from brutal_scholar import index as index_mod
from brutal_scholar.errors import IndexStale, NotFound
from brutal_scholar.index import Index, IndexSyncReport
from brutal_scholar.model import Entry, SyncReport, TextRef


def _ids(hits):
    return [(h.entry_id, h.score) for h in hits]


def test_an_empty_library_gets_an_empty_searchable_index(lib):
    idx = lib.index()
    report = idx.sync()
    assert isinstance(report, SyncReport)
    assert (report.added, report.removed, report.unchanged, report.rows) == (0, 0, 0, 0)
    st = idx.status()
    assert st["present"] and st["fresh"] and st["rows"] == 0 and st["keyword_index"]
    assert idx.search("anything at all") == []
    assert idx.search("anything", mode="exact") == []


def test_the_table_has_the_declared_schema(lib, three):
    lib.index().sync()
    schema = lib.table().schema
    assert schema.field("tier").type == "int8"
    assert str(schema.field("vector").type) == "fixed_size_list<item: float>[384]"
    assert set(schema.names) == {"row_id", "entry_id", "tier", "ord", "text", "fts_text", "kind", "year", "venue",
                                 "projects_s", "page", "section", "entry_fp", "vector"}


def test_sync_reports_and_is_idempotent(lib, three):
    emb = CountingEmbedder()
    first = lib.index(emb).sync()
    assert (first.added, first.unchanged, first.removed, first.rows) == (3, 0, 0, 12)     # 3 x (front + 3 chunks)
    assert first.embedded == 12 and len(emb.doc_texts) == 12
    emb2 = CountingEmbedder()
    second = lib.index(emb2).sync()
    assert (second.added, second.unchanged, second.removed, second.rows) == (0, 3, 0, 12)
    assert emb2.doc_calls == []
    assert json.loads(lib.paths.index_manifest.read_text())["entries"] == 3


def test_drop_and_rebuild_gives_identical_top_k(lib, three):
    idx = lib.index()
    idx.sync()
    queries = ["zebra herds on the savanna", "quantum qubits noise", "yeast bacteria bread", "collars rainfall fences"]
    before = [_ids(idx.search(q, k=3)) for q in queries]
    before_exact = [_ids(idx.search(q, k=3, mode="exact")) for q in queries]
    idx.drop()
    assert not lib.paths.index.exists()
    with pytest.raises(IndexStale):
        idx.search(queries[0])
    again = lib.index()
    report = again.sync()
    assert report.added == 3 and report.rows == 12
    assert [_ids(again.search(q, k=3)) for q in queries] == before
    assert [_ids(again.search(q, k=3, mode="exact")) for q in queries] == before_exact
    assert before[0][0][0] == three.zebra.id and before[1][0][0] == three.quantum.id


def test_a_changed_title_re_embeds_only_that_entry_and_leaves_no_duplicates(lib, three):
    lib.index().sync()
    entry = lib.store.get(three.zebra.id)
    entry.title = "Following Striped Horses Across the Plains"
    lib.store.update(entry)
    emb = CountingEmbedder()
    report = lib.index(emb).sync()
    assert (report.added, report.updated, report.unchanged, report.removed) == (1, 1, 2, 0)
    # Only the front row's text changed, so only it went through the model; the chunk vectors were kept.
    assert len(emb.doc_texts) == 1 and emb.doc_texts[0].startswith("Following Striped Horses Across the Plains. ")
    assert (report.embedded, report.reused) == (1, 3)
    rows = lib.rows()
    assert len(rows) == 12 and len({r["row_id"] for r in rows}) == 12
    assert Counter(r["entry_id"] for r in rows) == {three.zebra.id: 4, three.quantum.id: 4, three.bread.id: 4}
    front = [r for r in rows if r["entry_id"] == three.zebra.id and r["tier"] == 0]
    assert len(front) == 1 and front[0]["text"].startswith("Following Striped Horses")
    hits = lib.index().search("striped horses plains", k=3)
    assert hits[0].entry_id == three.zebra.id


def test_a_metadata_change_needs_no_model(lib, three):
    lib.index().sync()
    entry = lib.store.get(three.bread.id)
    entry.projects = ["bakery"]
    entry.venue = "Journal of Bread"
    lib.store.update(entry)
    emb = CountingEmbedder()
    report = lib.index(emb).sync()
    assert (report.added, report.embedded, report.reused) == (1, 0, 4)
    assert emb.doc_calls == []
    rows = lib.rows(("entry_id", "venue", "projects_s"))
    assert {(r["venue"], r["projects_s"]) for r in rows if r["entry_id"] == three.bread.id} == {("Journal of Bread", "|bakery|")}


def test_stored_vectors_are_reused_only_within_one_embedder(lib, three):
    """A table left without a manifest by another embedder must not lend its vectors."""
    lib.index(CountingEmbedder(fingerprint="old-model:384")).sync()
    lib.paths.index_manifest.unlink()
    emb = CountingEmbedder()
    report = lib.index(emb).sync()
    assert (report.added, report.embedded, report.reused) == (3, 12, 0)
    assert len(lib.rows()) == 12


def test_a_removed_entry_disappears(lib, three):
    idx = lib.index()
    idx.sync()
    assert idx.search("sourdough yeast bacteria", k=3)[0].entry_id == three.bread.id
    shutil.rmtree(lib.paths.library / three.bread.slug)
    report = lib.index().sync()
    assert (report.added, report.removed, report.unchanged, report.rows) == (0, 1, 2, 8)
    after = lib.index()
    assert three.bread.id not in [h.entry_id for h in after.search("sourdough yeast bacteria", k=10)]
    assert three.bread.id not in [h.entry_id for h in after.search("sourdough", k=10, mode="exact")]
    assert all(r["entry_id"] != three.bread.id for r in lib.rows())


def test_a_merged_entry_loses_its_rows(lib, three):
    lib.index().sync()
    gone = lib.store.get(three.quantum.id)
    gone.merged_into = three.zebra.id
    lib.store.update(gone)
    report = lib.index().sync()
    assert report.removed == 1 and report.rows == 8
    assert three.quantum.id not in [h.entry_id for h in lib.index().search("quantum qubits noise", k=10)]


def test_an_entry_that_shrinks_leaves_no_orphan_rows(lib, three):
    lib.index().sync()
    text_dir = lib.paths.library / three.zebra.slug / "text"
    shutil.rmtree(text_dir)                                   # no local text any more: no abstract, no chunks
    report = lib.index().sync()
    assert report.added == 1 and report.rows == 9
    mine = [r for r in lib.rows() if r["entry_id"] == three.zebra.id]
    assert [(r["tier"], r["text"]) for r in mine] == [(0, "Tracking Zebra Migration with Collars. ")]


def test_an_entry_with_no_text_and_no_abstract_is_skipped(lib):
    lib.add("")                                               # nothing to index
    kept = lib.add("Only a Title")
    report = lib.index().sync()
    assert (report.added, report.rows) == (1, 1)
    assert [r["entry_id"] for r in lib.rows()] == [kept.id]


def test_a_different_fingerprint_is_stale_then_rebuilt(lib, three):
    lib.index(CountingEmbedder(fingerprint="model-a:384")).sync()
    other = lib.index(CountingEmbedder(fingerprint="model-b:384"))
    st = other.status()
    assert st["present"] and not st["fresh"] and "different model" in st["reason"]
    with pytest.raises(IndexStale) as err:
        other.search("zebra herds")
    assert err.value.exit_code == 4 and "index sync" in err.value.fix
    with pytest.raises(IndexStale):
        other.search("zebra", mode="exact")
    with pytest.raises(IndexStale):
        other.similar(three.zebra.id)
    report = other.sync()
    assert report.rebuilt and (report.added, report.rows, report.embedded, report.reused) == (3, 12, 12, 0)
    assert other.status()["fresh"]
    assert other.search("zebra herds savanna", k=1)[0].entry_id == three.zebra.id
    assert json.loads(lib.paths.index_manifest.read_text())["embedder"] == "model-b:384"
    assert len(lib.rows()) == 12


def test_a_different_recipe_is_stale_then_rebuilt(lib, three, monkeypatch):
    lib.index().sync()
    monkeypatch.setattr(index_mod, "RECIPE", "something-else/v2")
    idx = lib.index()
    with pytest.raises(IndexStale):
        idx.search("zebra herds")
    report = idx.sync()
    assert report.rebuilt and report.added == 3 and report.embedded == 12
    assert idx.search("zebra herds", k=1)[0].entry_id == three.zebra.id
    assert json.loads(lib.paths.index_manifest.read_text())["recipe"] == "something-else/v2"


def test_an_unreadable_manifest_means_rebuild(lib, three):
    lib.index().sync()
    lib.paths.index_manifest.write_text("{ not json", encoding="utf-8")
    idx = lib.index()
    assert not idx.status()["fresh"]
    with pytest.raises(IndexStale):
        idx.search("zebra")
    assert idx.sync().rebuilt
    assert idx.search("zebra herds", k=1)[0].entry_id == three.zebra.id


def test_a_table_from_another_schema_is_replaced(lib, three):
    import lancedb
    import pyarrow as pa
    lance = lib.paths.index / "lance"
    lance.mkdir(parents=True)
    old = lancedb.connect(str(lance)).create_table(
        index_mod.TABLE, schema=pa.schema([("entry_id", pa.string()), ("entry_fp", pa.string()), ("text", pa.string())]))
    old.add([{"entry_id": "e-old", "entry_fp": "x", "text": "left over"}])
    idx = lib.index()
    with pytest.raises(IndexStale):
        idx.search("zebra")
    report = idx.sync()
    assert report.rebuilt and report.rows == 12
    assert "fts_text" in lib.table().schema.names
    assert idx.search("zebra herds", k=1)[0].entry_id == three.zebra.id


def test_the_manifest_is_written_only_after_a_successful_sync(lib, three):
    with pytest.raises(RuntimeError, match="the embedder died"):
        lib.index(CountingEmbedder(fail_on_call=1)).sync()
    assert not lib.paths.index_manifest.exists()
    idx = lib.index()
    assert not idx.status()["fresh"]
    with pytest.raises(IndexStale):
        idx.search("zebra herds")
    report = idx.sync()
    assert (report.added, report.rows) == (3, 12) and lib.paths.index_manifest.exists()
    assert idx.search("zebra herds", k=1)[0].entry_id == three.zebra.id


def test_a_sync_that_dies_between_batches_is_finished_by_the_next_one(lib, three, monkeypatch):
    monkeypatch.setattr(index_mod, "FLUSH_ROWS", 4)            # one entry per batch
    with pytest.raises(RuntimeError):
        lib.index(CountingEmbedder(fail_on_call=2)).sync()
    assert not lib.paths.index_manifest.exists()
    assert len(lib.rows()) == 4                                # the first batch landed whole
    emb = CountingEmbedder()
    report = lib.index(emb).sync()
    assert (report.added, report.unchanged, report.rows) == (2, 1, 12)
    assert len(emb.doc_texts) == 8                             # the finished entry was not embedded again
    rows = lib.rows()
    assert len({r["row_id"] for r in rows}) == 12 == len(rows)


def test_a_failed_incremental_sync_keeps_the_old_manifest_and_heals(lib, three, monkeypatch):
    lib.index().sync()
    stamp = lib.paths.index_manifest.read_text()
    for e in (three.zebra, three.quantum):
        entry = lib.store.get(e.id)
        entry.title = "Changed " + entry.title
        lib.store.update(entry)
    monkeypatch.setattr(index_mod, "FLUSH_ROWS", 4)
    with pytest.raises(RuntimeError):
        lib.index(CountingEmbedder(fail_on_call=2)).sync()
    assert lib.paths.index_manifest.read_text() == stamp
    report = lib.index().sync()
    assert report.added == 1 and report.rows == 12
    rows = lib.rows()
    assert len({r["row_id"] for r in rows}) == 12 == len(rows)
    assert sum(1 for r in rows if r["tier"] == 0 and r["text"].startswith("Changed ")) == 2


def test_duplicate_and_partial_rows_are_repaired(lib, three):
    lib.index().sync()
    table = lib.table()
    cols = table.to_arrow().to_pylist()
    table.add([r for r in cols if r["entry_id"] == three.zebra.id])                      # every zebra row twice
    table.delete(f"entry_id = '{three.quantum.id}' AND tier = 1 AND ord = 2")              # one quantum row lost
    assert len(lib.rows()) == 15
    emb = CountingEmbedder()
    report = lib.index(emb).sync()
    assert (report.added, report.unchanged, report.rows) == (2, 1, 12)
    assert len(emb.doc_texts) == 1                                                       # only the lost row is embedded
    rows = lib.rows()
    assert len({r["row_id"] for r in rows}) == 12 == len(rows)


def test_two_folders_claiming_one_id_make_one_set_of_rows(lib, three):
    src = lib.paths.library / three.zebra.slug
    shutil.copytree(src, lib.paths.library / (three.zebra.slug + "-copy"))
    report = lib.index().sync()
    assert report.rows == 12
    rows = lib.rows()
    assert len({r["row_id"] for r in rows}) == len(rows)


def test_sync_succeeds_with_a_warning_when_compaction_fails(lib, three, monkeypatch):
    def boom(self, table):
        raise OSError("The process cannot access the file because it is being used by another process")
    monkeypatch.setattr(Index, "_optimize", boom)
    idx = lib.index()
    report = idx.sync()
    assert isinstance(report, IndexSyncReport)
    assert report.rows == 12 and len(report.warnings) == 1 and "not compacted" in report.warnings[0]
    assert idx.status()["fresh"]
    assert idx.search("zebra herds", k=1)[0].entry_id == three.zebra.id
    assert idx.search("lovelace", mode="exact")[0].entry_id == three.zebra.id


def test_sync_succeeds_with_a_warning_when_the_keyword_index_cannot_be_refreshed(lib, three, monkeypatch):
    lib.index().sync()
    late = lib.add("A Late Paper on Okapi Tracking", abstract="Okapi live in forests. " + LONG)
    def boom(self, table):
        raise OSError("locked")
    monkeypatch.setattr(Index, "_refresh_fts", boom)
    idx = lib.index()
    report = idx.sync()
    assert report.added == 1 and any("keyword index" in w for w in report.warnings)
    assert idx.search("okapi forests", k=1)[0].entry_id == late.id
    # The old keyword index is still there, and rows it has not seen are scanned, so the new entry is found.
    assert idx.search("okapi", mode="exact")[0].entry_id == late.id


def test_a_first_sync_without_a_keyword_index_still_serves_vector_search(lib, three, monkeypatch):
    locked, real_refresh = [True], Index._refresh_fts

    def boom(self, table):
        if locked[0]:
            raise OSError("locked")
        return real_refresh(self, table)
    monkeypatch.setattr(Index, "_refresh_fts", boom)
    idx = lib.index()
    report = idx.sync()
    assert report.rows == 12 and any("keyword index" in w for w in report.warnings)
    assert idx.status()["fresh"] and not idx.status()["keyword_index"]
    assert idx.search("zebra herds", k=1)[0].entry_id == three.zebra.id
    with pytest.raises(IndexStale, match="keyword index is missing"):
        idx.search("zebra", mode="exact")
    locked[0] = False
    emb = CountingEmbedder()
    again = lib.index(emb).sync()                              # nothing changed, but the missing index is built
    assert (again.added, again.unchanged, again.warnings) == (0, 3, []) and emb.doc_calls == []
    assert lib.index().search("zebra", mode="exact")[0].entry_id == three.zebra.id


def test_an_unreadable_entry_keeps_its_rows_and_does_not_stop_the_sync(lib, three, monkeypatch):
    lib.index().sync()
    late = lib.add("Okapi Tracking", abstract="Okapi live in forests. " + LONG)
    real = lib.store.text_for

    class FlakyStore:
        def __getattr__(self, name):
            return getattr(lib.store, name)

        def text_for(self, entry_id, parser):
            if entry_id == three.quantum.id:
                raise UnicodeDecodeError("utf-8", bytes([255]), 0, 1, "invalid start byte")
            return real(entry_id, parser)
    idx = Index(lib.paths, FlakyStore(), CountingEmbedder())
    report = idx.sync()
    assert (report.added, report.removed, report.unchanged, report.rows) == (1, 0, 2, 13)
    assert len(report.warnings) == 1 and three.quantum.id in report.warnings[0]
    assert idx.search("quantum qubits noise", k=1)[0].entry_id == three.quantum.id       # its old rows still serve
    assert idx.search("okapi forests", k=1)[0].entry_id == late.id


def test_a_second_open_handle_does_not_block_sync(lib, three):
    lib.index().sync()
    reader = lib.table()                                       # another handle on the same table
    assert reader.count_rows() == 12
    late = lib.add("Okapi Tracking", abstract="Okapi live in forests. " + LONG)
    shutil.rmtree(lib.paths.library / three.bread.slug)
    report = lib.index().sync()
    assert (report.added, report.removed, report.rows, report.warnings) == (1, 1, 9, [])
    assert reader.count_rows() == 12                           # the old handle is a snapshot
    assert lib.index().search("okapi forests", k=1)[0].entry_id == late.id


def test_dry_run_writes_nothing(lib, three):
    idx = lib.index()
    planned = idx.sync(dry_run=True)
    assert (planned.added, planned.rows) == (3, 0)
    assert not lib.paths.index_manifest.exists() and not (lib.paths.index / "lance").exists()
    idx.sync()
    entry = lib.store.get(three.zebra.id)
    entry.title = "Changed"
    lib.store.update(entry)
    shutil.rmtree(lib.paths.library / three.bread.slug)
    emb = CountingEmbedder()
    planned = lib.index(emb).sync(dry_run=True)
    assert (planned.added, planned.updated, planned.removed, planned.unchanged, planned.rows) == (1, 1, 1, 1, 12)
    assert emb.doc_calls == [] and len(lib.rows()) == 12


def test_status_and_exact_search_never_load_a_model(lib, three, monkeypatch):
    lib.index().sync()
    import brutal_scholar.embed as embed_mod

    def no_model(*a, **k):
        raise AssertionError("the embedder was loaded")
    monkeypatch.setattr(embed_mod, "get_embedder", no_model)
    idx = Index(lib.paths, lib.store)                          # no embedder handed in
    assert idx.status()["fresh"]
    assert idx.search("lovelace", mode="exact")[0].entry_id == three.zebra.id
    assert idx.sync().unchanged == 3                           # nothing to embed, so nothing is loaded
    with pytest.raises(AssertionError):
        idx.search("zebra herds")


class _BigStore:
    """5,000 entries held in memory: enough to exercise batching without 5,000 folders."""

    def __init__(self, n):
        self.n = n

    def _entry(self, i):
        return Entry(id=f"e-{i:010d}", slug=f"s{i}", title=f"Paper {i} on topic{i % 50}", year=2000 + i % 25,
                     kind="reference", abstract=f"unique{i} " + LONG)

    def iter_entries(self):
        return (self._entry(i) for i in range(self.n))

    def get(self, ref):
        if not ref.startswith("e-"):
            raise NotFound(f"No entry {ref!r}.")
        return self._entry(int(ref.split("-")[1]))

    def text_for(self, entry_id, parser):
        i = int(entry_id.split("-")[1])
        if i % 10:
            return None
        return TextRef(path="", key="k", parser="pypdf",
                       markdown=json.dumps({"abstract": f"unique{i} " + LONG, "intro": f"intro{i} " + words(1500, "x")}))

    def best_text(self, entry_id):
        return None


def test_five_thousand_entries_are_embedded_in_bounded_batches(lib):
    store = _BigStore(5000)
    emb = CountingEmbedder()
    said = []
    idx = Index(lib.paths, store, emb)
    report = idx.sync(progress=said.append)
    assert report.added == 5000 and report.rows == 5000 + 500 * 2          # every tenth entry has two chunks
    assert max(len(call) for call in emb.doc_calls) <= index_mod.FLUSH_ROWS + 3
    assert len(emb.doc_calls) >= report.rows // (index_mod.FLUSH_ROWS + 3)
    assert len(said) == len(emb.doc_calls) and said[-1] == "index: 5000 entries written (6000 rows)"
    assert idx.search("unique4321 4321 topic21 paper", k=1)[0].entry_id == "e-0000004321"
    assert idx.search("unique1230", k=1, mode="exact")[0].entry_id == "e-0000001230"
    again = Index(lib.paths, store, CountingEmbedder()).sync()
    assert (again.added, again.unchanged, again.embedded) == (0, 5000, 0)


_HOLDER = """
import sys, lancedb
table = lancedb.connect(sys.argv[1]).open_table("chunks")
rows = table.search().select(["entry_id"]).limit(1000).to_arrow().num_rows
hits = table.search("zebra", query_type="fts", fts_columns="fts_text").select(["entry_id", "_score"]).limit(5).to_list()
print("ready", rows, len(hits), flush=True)
sys.stdin.readline()                      # keep the table open until the parent says so
print("still", table.count_rows(), flush=True)
"""


def test_another_process_holding_the_table_open_does_not_break_sync_or_drop(lib, three):
    """On Windows an open file cannot be deleted; a reader in another process must not stop a sync."""
    import subprocess
    import sys
    lib.index().sync()
    holder = subprocess.Popen([sys.executable, "-c", _HOLDER, str(lib.paths.index / "lance")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().split() == ["ready", "12", "2"]      # 12 rows; zebra's front and a chunk
        late = lib.add("Okapi Tracking", abstract="Okapi live in forests. " + LONG)
        shutil.rmtree(lib.paths.library / three.bread.slug)
        idx = lib.index()
        report = idx.sync()                                  # deletes, adds, re-indexes and compacts under the reader
        assert (report.added, report.removed, report.rows) == (1, 1, 9)
        assert all("not compacted" in w or "keyword index" in w for w in report.warnings)   # tolerated, never fatal
        assert idx.search("okapi forests", k=1)[0].entry_id == late.id
        assert idx.search("okapi", mode="exact")[0].entry_id == late.id
        idx.drop()                                          # must leave either nothing or something sync can repair
        assert not lib.paths.index_manifest.exists()
        with pytest.raises(IndexStale):
            lib.index().search("okapi")
        rebuilt = lib.index().sync()
        assert rebuilt.rows == 9 and lib.index().search("okapi forests", k=1)[0].entry_id == late.id
        holder.stdin.write("go\n")
        holder.stdin.flush()
        holder.stdout.readline()
    finally:
        holder.kill()
        holder.wait(timeout=10)
