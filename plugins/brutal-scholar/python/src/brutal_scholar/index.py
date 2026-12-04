"""The search index: a rebuildable cache over the plain files (ADR 0002). WORKSTREAM E owns this file.

One LanceDB table, `chunks`. No ANN index: at library scale a flat scan is exact
and takes milliseconds. `Index.sync()` is the only write path; it compares each
entry's fingerprint with the table and rewrites only what changed.

Vector search is the default. Exact (keyword) search is a separate mode and the
two are never fused: the bake-off measured that fusing BM25 into the ranking
lowered recall.

API facts checked against lancedb 0.42.1 on 2026-12-04:
  * `db.table_exists([name])` is the supported existence check. `db.table_names()` is
    deprecated; `db.list_tables()` returns a `TableListing` (iterable over all names,
    `.tables` holds one page of 100);
  * `.where()` prefilters by default; `.distance_type("cosine")` sets the metric;
  * `table.search().select([...]).limit(n).to_arrow()` is a cheap column scan (the
    default limit is 10, so a scan must pass one);
  * `.select([...])` on a search must name `_distance` / `_score` itself (leaving them
    to autoprojection logs a deprecation warning);
  * `table.create_index(column, config=FTS(...), replace=True)` builds the native
    full-text index (`create_fts_index` is deprecated). The index can be built on an
    empty table and a row added afterwards is found without `optimize()`. With no
    index at all, a search raises ValueError, but one that names `fts_columns` returns
    no rows silently, so the index is checked for first. Queries are plain words (OR),
    no syntax, no stemming as configured here;
  * `contains(col, 'x')` works in a filter, so no LIKE wildcards need escaping;
  * a table handle is a snapshot: rows another handle adds are not seen until the
    table is opened again, so every operation here opens the table afresh;
  * `create_table(..., mode="overwrite")` replaces a table (and drops its indexes).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import warnings
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Callable, Iterable

from .contracts import (ABSTRACT_MIN_FOR_STANDALONE, CHUNK_MAX, CHUNK_MIN_CHARS, CHUNK_SIZE, EMBED_DIM,
                        INTRO_FALLBACK_CHARS, RECIPE, TIER_FRONT, TIER_INTRO, Embedder)
from .errors import BSError, IndexStale, NotFound, UsageError
from .fsutil import write_json_atomic
from .model import KINDS, Entry, Hit, Ids, Row, SyncReport, now_iso
from .paths import DataPaths
from .text import front

TABLE = "chunks"
SCHEMA_VERSION = 2            # 2: the fts_text column
FLUSH_ROWS = 256              # rows embedded and written per batch (entries are never split)
DELETE_BATCH = 500            # entry ids per delete statement
MAX_K = 100
MODES = ("vector", "exact")
_COLUMNS = ["entry_id", "tier", "ord", "text"]


IndexSyncReport = SyncReport      # the fields this module added now live on model.SyncReport; the name is kept


# ------------------------------------------------------------------ the frozen recipe
def intro_chunks(intro: str) -> list[str]:
    """Slices of the intro: CHUNK_SIZE chars, at most CHUNK_MAX, short tails dropped (bake-off recipe)."""
    return [intro[i:i + CHUNK_SIZE] for i in range(0, min(len(intro), CHUNK_SIZE * CHUNK_MAX), CHUNK_SIZE)
            if len(intro[i:i + CHUNK_SIZE]) > CHUNK_MIN_CHARS]


def index_rows(entry: Entry, text_md: str | None) -> list[Row]:
    """The rows an entry contributes, from plain files only. Pure: no I/O, no model.

    Local text comes first (that is what the recipe was measured on); an entry
    with no text, such as a lead, falls back to its stored abstract.
    """
    if entry.merged_into:
        return []
    fr = front(text_md) if text_md else None
    abstract = (fr.abstract if fr else "") or (entry.abstract or "")
    intro = fr.intro if fr else ""
    if len(abstract) < ABSTRACT_MIN_FOR_STANDALONE:
        abstract = (abstract + " " + intro[:INTRO_FALLBACK_CHARS]).strip()
    title = entry.title if (entry.title or "").strip() else ""      # a blank title is no title
    doc = (title + ". " + abstract) if title else abstract
    if not doc.strip():
        return []
    common = dict(entry_id=entry.id, kind=entry.kind, year=int(entry.year or 0), venue=entry.venue or "",
                  projects_s=("|" + "|".join(entry.projects) + "|") if entry.projects else "")
    rows = [Row(row_id=f"{entry.id}:{TIER_FRONT}:0", tier=TIER_FRONT, ord=0, text=doc, **common)]
    for i, piece in enumerate(intro_chunks(intro)):
        rows.append(Row(row_id=f"{entry.id}:{TIER_INTRO}:{i}", tier=TIER_INTRO, ord=i, text=piece, **common))
    return rows


def fts_text(entry: Entry, row: Row) -> str:
    """What exact search matches a row on. Pure.

    The front row also carries the author names, the venue and the year, so a
    family name or a venue finds the paper. The embedded `text` is not touched.
    """
    if row.tier != TIER_FRONT:
        return row.text
    extra = [a.name for a in entry.authors if a.name]
    if entry.venue:
        extra.append(entry.venue)
    if entry.year:
        extra.append(str(entry.year))
    return "\n".join([row.text, *extra])


def _sha(payload) -> str:
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()


def embed_key(embedder_fp: str) -> str:
    """Short tag of the embedder and the recipe: vectors are comparable only within one tag."""
    return hashlib.sha1((embedder_fp + "\n" + RECIPE).encode("utf-8")).hexdigest()[:8]


def entry_fingerprint(rows: list[Row], fts: list[str], embedder_fp: str) -> str:
    """<embed key>:<texts>:<everything else>. Any change in an entry's rows changes it."""
    texts = _sha([[r.tier, r.ord, r.text] for r in rows])[:12]
    meta = _sha([[r.kind, r.year, r.venue, r.projects_s, r.page, r.section, f] for r, f in zip(rows, fts)])[:12]
    return f"{embed_key(embedder_fp)}:{texts}:{meta}"


# ------------------------------------------------------------------ filters
def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


@dataclass(frozen=True)
class Filters:
    kinds: tuple[str, ...] = ()
    year_lo: int | None = None
    year_hi: int | None = None
    venue: str = ""
    project: str = ""

    def where(self, base: str | None = None) -> str | None:
        parts = [base] if base else []
        if self.kinds:
            parts.append("kind IN (" + ", ".join(_sql_str(k) for k in self.kinds) + ")")
        if self.year_lo is not None or self.year_hi is not None:      # an unknown year (0) never matches
            parts.append(f"year >= {max(1, self.year_lo or 1)}")
        if self.year_hi is not None:
            parts.append(f"year <= {self.year_hi}")
        if self.venue:
            parts.append(f"contains(lower(venue), {_sql_str(self.venue.lower())})")
        if self.project:
            parts.append(f"contains(projects_s, {_sql_str('|' + self.project + '|')})")
        return " AND ".join(f"({p})" for p in parts) if parts else None

    def passes(self, entry: Entry) -> bool:
        """The same test on an entry from the plain files (used for an identifier lookup)."""
        year = int(entry.year or 0)
        return ((not self.kinds or entry.kind in self.kinds)
                and ((self.year_lo is None and self.year_hi is None) or year >= max(1, self.year_lo or 1))
                and (self.year_hi is None or year <= self.year_hi)
                and (not self.venue or self.venue.lower() in (entry.venue or "").lower())
                and (not self.project or self.project in entry.projects))


_YEAR = re.compile(r"\s*(\d{4})?\s*(-|–|\.\.)?\s*(\d{4})?\s*")


def parse_filters(filters: "dict | Filters | None") -> Filters:
    """Filters: kind (one or several), year ("2021", "2019-2023", "2019-", "-2023"), venue (substring), project."""
    if isinstance(filters, Filters):
        return filters
    f = {k: v for k, v in (filters or {}).items() if v not in (None, "", [], ())}
    unknown = sorted(set(f) - {"kind", "year", "venue", "project"})
    if unknown:
        raise UsageError(f"Unknown search filter: {', '.join(unknown)}.", "Filters are kind, year, venue and project.")
    kinds = f.get("kind", ())
    kinds = tuple(kinds) if isinstance(kinds, (list, tuple, set)) else (kinds,)
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        raise UsageError(f"Unknown kind: {', '.join(map(str, bad))}.", "Kinds are " + ", ".join(KINDS) + ".")
    lo = hi = None
    if "year" in f:
        m = _YEAR.fullmatch(str(f["year"]))
        if not m or not (m.group(1) or m.group(3)) or (m.group(1) and m.group(3) and not m.group(2)):
            raise UsageError(f"Bad --year {f['year']!r}.", "Use a year (2021) or a range (2019-2023).")
        lo = int(m.group(1)) if m.group(1) else None
        hi = int(m.group(3)) if m.group(3) else (None if m.group(2) else lo)
        if lo is not None and hi is not None and lo > hi:
            lo, hi = hi, lo
    return Filters(kinds=kinds, year_lo=lo, year_hi=hi, venue=str(f.get("venue", "")).strip(),
                   project=str(f.get("project", "")))


def build_where(filters: "dict | Filters | None", base: str | None = None) -> str | None:
    return parse_filters(filters).where(base)


# ------------------------------------------------------------------ identifiers in a query
_DOI_Q = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/\S+)$", re.I)
_ARXIV_PRE = r"(?:arxiv:\s*|https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/)?"
_ARXIV_Q = re.compile(r"^" + _ARXIV_PRE + r"(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?$", re.I)
_ARXIV_OLD_Q = re.compile(r"^" + _ARXIV_PRE + r"([a-z\-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?$", re.I)
_ACL_Q = re.compile(r"^(?:https?://(?:www\.)?aclanthology\.org/)?(\d{4}\.[a-z0-9\-]+\.\d+|[a-z]\d{2}-\d{4})"
                    r"(?:\.pdf)?/?$", re.I)
_OPENALEX_Q = re.compile(r"^(?:https?://openalex\.org/)?(w\d{4,})$", re.I)
_REF_Q = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{1,100}$")
_ENTRY_ID_Q = re.compile(r"^e-[0-9a-f]{6,}$")


def identifier_ids(query: str) -> Ids | None:
    """The external identifier a query consists of (DOI, arXiv, ACL Anthology, OpenAlex), or None."""
    q = query.strip()
    if m := _DOI_Q.match(q):
        return Ids(doi=m.group(1))
    if m := _ARXIV_Q.match(q) or _ARXIV_OLD_Q.match(q):
        return Ids(arxiv=m.group(1).lower())
    if m := _ACL_Q.match(q):
        return Ids(acl=m.group(1).lower())
    if m := _OPENALEX_Q.match(q):
        return Ids(openalex=m.group(1).upper())
    return None


def looks_like_ref(query: str) -> bool:
    """One token that could be an entry id or a slug."""
    return bool(_REF_Q.match(query.strip()))


# ------------------------------------------------------------------ the index
class Index:
    def __init__(self, paths: DataPaths, store, embedder: Embedder | None = None):
        self.paths = paths
        self.store = store
        self._embedder = embedder
        self._db = None

    # -- plumbing --------------------------------------------------------------
    @property
    def embedder(self) -> Embedder:
        """The embedder, loaded on first use (reading the index status never loads a model)."""
        if self._embedder is None:
            from .embed import get_embedder
            self._embedder = get_embedder(configured_threads=self._configured_threads())
        return self._embedder

    def _configured_threads(self) -> int | None:
        """The data folder's `embed_threads` setting; the env var and `--threads` win over it (embed.threads_setting)."""
        try:
            from .config import load_config
            return load_config(self.paths).embed_threads
        except Exception:              # an unreadable config must not stop a search
            return None

    def _expected_fp(self) -> str:
        if self._embedder is not None:
            return self._embedder.fingerprint
        from .embed import current_fingerprint
        return current_fingerprint()

    @property
    def _lance_dir(self):
        return self.paths.index / "lance"

    def _connect(self):
        if self._db is None:
            import lancedb
            self._lance_dir.mkdir(parents=True, exist_ok=True)
            self._db = lancedb.connect(str(self._lance_dir))
        return self._db

    def _table(self):
        """The table at its latest version, or None when there is none (or it cannot be opened)."""
        if not self._lance_dir.exists():
            return None
        db = self._connect()       # a missing or broken lancedb must surface as itself, not as "no index"
        try:
            return db.open_table(TABLE) if db.table_exists([TABLE]) else None
        except Exception:
            return None            # a broken cache is the same as no cache: sync rebuilds it

    def _stamp(self) -> dict:
        return {"recipe": RECIPE, "embedder": self._expected_fp(), "dim": EMBED_DIM, "schema": SCHEMA_VERSION}

    def _manifest(self) -> dict | None:
        try:
            m = json.loads(self.paths.index_manifest.read_text(encoding="utf-8"))
            return m if isinstance(m, dict) else {}
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return {}              # unreadable: treated as a manifest that does not match

    def _manifest_ok(self, manifest: dict | None = None) -> bool:
        m = self._manifest() if manifest is None else manifest
        return bool(m) and all(m.get(k) == v for k, v in self._stamp().items())

    @staticmethod
    def _schema():
        import pyarrow as pa
        return pa.schema([
            ("row_id", pa.string()), ("entry_id", pa.string()), ("tier", pa.int8()), ("ord", pa.int32()),
            ("text", pa.string()), ("fts_text", pa.string()), ("kind", pa.string()), ("year", pa.int32()),
            ("venue", pa.string()), ("projects_s", pa.string()), ("page", pa.int32()), ("section", pa.string()),
            ("entry_fp", pa.string()), ("vector", pa.list_(pa.float32(), EMBED_DIM)),
        ])

    # -- write path ------------------------------------------------------------
    def _create(self, records: list[dict] | None):
        """A new table, replacing whatever unusable one is in the way."""
        db = self._connect()
        try:
            mode = "overwrite" if db.table_exists([TABLE]) else "create"
        except Exception:
            mode = "overwrite"
        return db.create_table(TABLE, data=records or None, schema=self._schema(), mode=mode)

    def drop(self) -> None:
        """Delete the index: the manifest and the table, nothing else under index/.

        The manifest goes first, so a folder that could not be removed whole
        (a file held open on Windows) is never searched; the next sync repairs it.
        """
        self._db = None
        try:
            self.paths.index_manifest.unlink()
        except OSError:
            pass
        shutil.rmtree(self._lance_dir, ignore_errors=True)
        try:
            self.paths.index.rmdir()          # only when nothing else lives there
        except OSError:
            pass

    def _text_for(self, entry: Entry) -> str | None:
        # The recipe was measured on pypdf text, so the front and intro rows use it when it exists.
        ref = self.store.text_for(entry.id, "pypdf") or self.store.best_text(entry.id)
        return ref.markdown if ref else None

    def _existing(self, table) -> dict[str, tuple[str | None, int]]:
        """entry id -> (fingerprint, row count). The fingerprint is None when an entry's rows disagree."""
        scan = table.search().select(["entry_id", "entry_fp"]).limit(100_000_000).to_arrow()
        state: dict[str, tuple[str | None, int]] = {}
        for eid, fp in zip(scan.column("entry_id").to_pylist(), scan.column("entry_fp").to_pylist()):
            cur = state.get(eid)
            state[eid] = (fp, 1) if cur is None else (cur[0] if cur[0] == fp else None, cur[1] + 1)
        return state

    def _delete(self, table, entry_ids: list[str]) -> None:
        for i in range(0, len(entry_ids), DELETE_BATCH):
            table.delete("entry_id IN (" + ", ".join(_sql_str(e) for e in entry_ids[i:i + DELETE_BATCH]) + ")")

    def _stored_vectors(self, table, entry_ids: list[str], key: str) -> dict[str, tuple[str, list]]:
        """row id -> (text, vector) for rows of these entries that this embedder and recipe made."""
        out: dict[str, tuple[str, list]] = {}
        for i in range(0, len(entry_ids), DELETE_BATCH):
            where = "entry_id IN (" + ", ".join(_sql_str(e) for e in entry_ids[i:i + DELETE_BATCH]) + ")"
            got = (table.search().where(where).select(["row_id", "text", "entry_fp", "vector"])
                   .limit(100_000_000).to_arrow())
            for rid, text, fp, vec in zip(got.column("row_id").to_pylist(), got.column("text").to_pylist(),
                                          got.column("entry_fp").to_pylist(), got.column("vector").to_pylist()):
                if fp and fp.startswith(key + ":") and vec is not None:
                    out[rid] = (text, vec)
        return out

    def _flush(self, table, batch: list, existing: dict, report: IndexSyncReport):
        """Write one batch of entries: reuse or compute vectors, delete their old rows, add the new ones.

        An entry's rows always go in one `add`, so a crash leaves each entry whole,
        missing or untouched, and the next sync repairs it from the fingerprints.
        """
        replaced = [eid for eid, _fp, _rows, _fts in batch if eid in existing]
        key = embed_key(self._expected_fp())
        stored = self._stored_vectors(table, replaced, key) if (table is not None and replaced) else {}
        flat = [(fp, r, f) for _eid, fp, rows, fts in batch for r, f in zip(rows, fts)]
        vectors: list = [None] * len(flat)
        todo = []
        for i, (_fp, r, _f) in enumerate(flat):
            kept = stored.get(r.row_id)
            if kept is not None and kept[0] == r.text:
                vectors[i] = kept[1]
            else:
                todo.append(i)
        if todo:
            made = self.embedder.docs([flat[i][1].text for i in todo])
            if getattr(made, "shape", None) != (len(todo), EMBED_DIM):
                raise BSError("The embedder returned vectors of the wrong shape.", "Run `brutal-scholar models status`.",
                              code="EMBEDDER_BROKEN")
            for j, i in enumerate(todo):
                vectors[i] = made[j].tolist()
        records = [{**asdict(r), "fts_text": f, "entry_fp": fp, "vector": vectors[i]}
                   for i, (fp, r, f) in enumerate(flat)]
        if table is None:
            table = self._create(records)
        else:
            if replaced:
                self._delete(table, replaced)
            table.add(records)
        report.updated += len(replaced)
        report.embedded += len(todo)
        report.reused += len(flat) - len(todo)
        return table

    @staticmethod
    def _fts_config():
        from lancedb.index import FTS
        # Exact words: no stemming, no stop-word list; case and accents are folded.
        return FTS(base_tokenizer="simple", lower_case=True, stem=False, remove_stop_words=False, ascii_folding=True)

    def _has_fts(self, table) -> bool:
        try:
            return any(list(getattr(ix, "columns", [])) == ["fts_text"] for ix in table.list_indices())
        except Exception:
            return False

    def _refresh_fts(self, table) -> None:
        table.create_index("fts_text", config=self._fts_config(), replace=True)

    def _optimize(self, table) -> None:
        table.optimize()

    def purge_deleted(self, entry_ids: Iterable[str] = ()) -> bool:
        """Remove deleted rows from disk for good. True when the table's files now hold live rows only.

        `entry_ids`: entries whose rows are deleted first (no model is needed for
        that, unlike a sync). An entry that still exists gets its rows back from
        its plain files at the next sync.

        `table.delete` only marks rows: their text stays in the data files, and in
        the files of every older table version, until it is compacted away. That
        is fine for a cache, but not for text removed for privacy (a file the
        researcher marked personal). This rewrites every fragment that carries a
        deletion, rebuilds the keyword index over what is left, and deletes the
        files of all older versions.

        Checked on lancedb 0.42.1: `optimize(cleanup_older_than=timedelta(0),
        delete_unverified=True, compaction_options={"materialize_deletions": True,
        "materialize_deletions_threshold": 0.0})`. Without the threshold a fragment
        keeps its deleted rows until a tenth of it is deleted. `delete_unverified`
        also removes files a killed sync left half-written, which may hold the
        same text. Ingest holds its run lock while it purges; a search or an
        `index sync` running in another process at that very moment may fail and
        is simply run again (the index is a cache: `index sync --rebuild` always
        restores it).
        """
        table = self._table()
        if table is None:
            return True
        ids = sorted({str(e) for e in entry_ids if e})
        try:
            if ids:
                self._delete(table, ids)
                table = self._table() or table
            self._refresh_fts(table)          # the old keyword index held the deleted rows' words
        except Exception:
            return False
        try:
            with warnings.catch_warnings():   # lancedb warns that older versions go: that is the point here
                warnings.simplefilter("ignore", UserWarning)
                table.optimize(cleanup_older_than=timedelta(0), delete_unverified=True,
                               compaction_options={"materialize_deletions": True,
                                                   "materialize_deletions_threshold": 0.0})
        except Exception:
            return False
        return True

    def sync(self, progress: Callable[[str], None] | None = None, *, dry_run: bool = False) -> SyncReport:
        """Make the table match the plain files. Idempotent; safe to rerun after a crash.

        `progress` gets a short line after each batch. With `dry_run` nothing is
        written and the report says what a sync would do.
        """
        t0 = time.time()
        say = progress or (lambda _msg: None)
        report = IndexSyncReport()
        manifest = self._manifest()
        if manifest is not None and not self._manifest_ok(manifest):
            report.rebuilt = True             # a different model, recipe or schema: rebuild from plain files
            if not dry_run:
                self.drop()
        table = None if (dry_run and report.rebuilt) else self._table()
        if table is not None and sorted(table.schema.names) != sorted(self._schema().names):
            report.rebuilt = True             # left by another version of this code: replaced on the first write
            table = None
        existing = self._existing(table) if table is not None else {}
        fp_embed = self._expected_fp()

        wanted: set[str] = set()
        seen: set[str] = set()
        batch: list = []
        batch_rows = written_rows = unreadable = 0
        for entry in self.store.iter_entries():
            if not entry.id or entry.id in seen:
                continue                      # two folders claiming one id must not make duplicate rows
            seen.add(entry.id)
            try:
                rows = index_rows(entry, self._text_for(entry))
            except Exception as exc:          # one unreadable entry must not stop the library's sync
                unreadable += 1
                if unreadable <= 5:
                    report.warnings.append(f"Entry {entry.id} could not be read ({type(exc).__name__}); "
                                           "its rows in the index were left as they are.")
                wanted.add(entry.id)
                continue
            if not rows:
                continue
            wanted.add(entry.id)
            fts = [fts_text(entry, r) for r in rows]
            fp = entry_fingerprint(rows, fts, fp_embed)
            if existing.get(entry.id) == (fp, len(rows)):
                report.unchanged += 1
                continue
            report.added += 1
            if dry_run:
                report.updated += 1 if entry.id in existing else 0
                continue
            batch.append((entry.id, fp, rows, fts))
            batch_rows += len(rows)
            if batch_rows >= FLUSH_ROWS:
                table = self._flush(table, batch, existing, report)
                written_rows += batch_rows
                batch, batch_rows = [], 0
                say(f"index: {report.added} entries written ({written_rows} rows)")
        if batch:
            table = self._flush(table, batch, existing, report)
            written_rows += batch_rows
            say(f"index: {report.added} entries written ({written_rows} rows)")

        if unreadable > 5:
            report.warnings.append(f"{unreadable - 5} more entries could not be read.")
        gone = [eid for eid in existing if eid not in wanted]
        report.removed = len(gone)
        if dry_run:
            report.rows = table.count_rows() if table is not None else 0
            report.seconds = round(time.time() - t0, 2)
            return report
        if table is None:                     # an empty library still gets a table, so search answers with no hits
            table = self._create(None)
        if gone:
            self._delete(table, gone)
        if report.added or gone or not self._has_fts(table):
            try:
                self._refresh_fts(table)
            except Exception as exc:
                report.warnings.append(f"The keyword index was not refreshed ({type(exc).__name__}); exact search "
                                       "may be slower or miss new entries until the next `index sync`.")
            try:
                self._optimize(table)
            except Exception as exc:          # e.g. another process holds the files on Windows
                report.warnings.append(f"The index was not compacted ({type(exc).__name__}); it is complete and "
                                       "searchable, and the next `index sync` tries again.")
        try:
            report.rows = self._table().count_rows()
        except Exception:
            report.rows = table.count_rows()
        report.seconds = round(time.time() - t0, 2)
        # Written last: a sync that died above leaves the old manifest (or none) and is simply run again.
        self.paths.index.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.paths.index_manifest, {**self._stamp(), "entries": len(wanted), "rows": report.rows,
                                                      "synced_at": now_iso()})
        return report

    # -- read path -------------------------------------------------------------
    def status(self) -> dict:
        """Whether the index exists and matches the current model and recipe. Loads no model."""
        m = self._manifest()
        table = self._table()
        fresh = table is not None and self._manifest_ok(m)
        if table is None:
            reason = "There is no index yet."
        elif m is None:
            reason = "The last sync did not finish."
        elif not fresh:
            reason = "The index was built with a different model, recipe or schema."
        else:
            reason = None
        return {"present": table is not None, "fresh": fresh, "reason": reason,
                "rows": table.count_rows() if table is not None else 0,
                "entries": (m or {}).get("entries") if fresh else None,
                "keyword_index": self._has_fts(table) if table is not None else False,
                "manifest": m or None, "expected": self._stamp()}

    def _require(self):
        table = self._table()
        if table is None or not self._manifest_ok():
            raise IndexStale()
        return table

    @staticmethod
    def _k(k: int) -> int:
        return max(1, min(MAX_K, int(k)))

    @staticmethod
    def _rank(scored: list[tuple[float, dict]], k: int, mode: str) -> list[Hit]:
        """Best row per entry, then best entries first. Ties break the same way every time."""
        best: dict[str, tuple[float, dict]] = {}
        for score, r in scored:
            cur = best.get(r["entry_id"])
            if cur is None or (-score, r["tier"], r["ord"]) < (-cur[0], cur[1]["tier"], cur[1]["ord"]):
                best[r["entry_id"]] = (score, r)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))[:k]
        return [Hit(entry_id=eid, score=round(score, 4), tier=int(r["tier"]), text=r["text"], mode=mode)
                for eid, (score, r) in ranked]

    def _vector_hits(self, table, vector, where: str | None, k: int, mode: str) -> list[Hit]:
        fetch = max(200, 8 * k)
        q = table.search(list(map(float, vector)), vector_column_name="vector").distance_type("cosine")
        if where:
            q = q.where(where)
        raw = q.select([*_COLUMNS, "_distance"]).limit(fetch).to_list()
        return self._rank([(1.0 - float(r["_distance"]), r) for r in raw], k, mode)

    def _keyword_hits(self, table, query: str, where: str | None, k: int) -> list[Hit]:
        # Asked for by column, a table with no full-text index answers with no rows instead of an error.
        if not self._has_fts(table):
            raise IndexStale("The keyword index is missing.")
        fetch = max(200, 8 * k)
        q = table.search(query, query_type="fts", fts_columns="fts_text")
        if where:
            q = q.where(where)
        raw = q.select([*_COLUMNS, "_score"]).limit(fetch).to_list()
        return self._rank([(float(r["_score"]), r) for r in raw], k, "exact")

    def _live(self, ref: str) -> Entry:
        """The entry for an id or slug, following merges to the entry that survived."""
        entry = self.store.get(ref)
        for _ in range(8):
            if not entry.merged_into:
                break
            entry = self.store.get(entry.merged_into)
        return entry

    def _front_text(self, table, entry: Entry) -> str:
        got = (table.search().where(f"entry_id = {_sql_str(entry.id)} AND tier = {TIER_FRONT}")
               .select(["text"]).limit(1).to_arrow())
        return got.column("text")[0].as_py() if got.num_rows else (entry.title or "")

    def _names_an_entry(self, table, token: str) -> bool:
        """Cheap test before asking the store: an ordinary one-word query must not cost a walk of the library."""
        if not looks_like_ref(token):
            return False
        if _ENTRY_ID_Q.match(token):
            return True
        try:
            if (self.paths.library / token / "entry.md").is_file():          # a slug
                return True
        except OSError:
            pass
        return table.count_rows(f"entry_id = {_sql_str(token)}") > 0

    def _identifier_hit(self, table, query: str, flt: Filters) -> Hit | None:
        """A query that is an identifier (DOI, arXiv, ACL, OpenAlex, entry id, slug) names one entry."""
        entry = None
        ids = identifier_ids(query)
        if ids is not None:
            from .identity import IdentityIndex
            match = IdentityIndex(self.store).find(ids)
            if match is not None:
                try:
                    entry = self._live(match.entry_id)
                except NotFound:
                    entry = None
        if entry is None and self._names_an_entry(table, query.strip()):
            try:
                entry = self._live(query.strip())
            except NotFound:
                entry = None
        if entry is None or entry.merged_into or not flt.passes(entry):
            return None
        return Hit(entry_id=entry.id, score=1.0, tier=TIER_FRONT, text=self._front_text(table, entry), mode="exact")

    def search(self, query: str, k: int = 10, filters: dict | None = None, mode: str = "vector") -> list[Hit]:
        """Papers, best first.

        vector: the best cosine over each paper's front and intro rows.
        exact:  a query that is an identifier returns that one entry with score 1.0;
                otherwise a keyword match on the same rows (plus authors, venue, year).
        The two are never fused (the bake-off showed fusion hurts).
        """
        if mode not in MODES:
            raise UsageError(f"Unknown search mode {mode!r}.", "Use vector or exact.")
        query = (query or "").strip()
        if not query:
            raise UsageError("The query is empty.", "Pass some words to search for.")
        k = self._k(k)
        flt = parse_filters(filters)
        table = self._require()
        where = flt.where(base=f"tier <= {TIER_INTRO}")
        if mode == "exact":
            hit = self._identifier_hit(table, query, flt)
            return [hit] if hit is not None else self._keyword_hits(table, query, where, k)
        return self._vector_hits(table, self.embedder.queries([query])[0], where, k, "vector")

    def similar(self, ref: str, k: int = 10, filters: dict | None = None) -> list[Hit]:
        """More like this paper: its front vector is the query, and the paper itself is left out."""
        k = self._k(k)
        flt = parse_filters(filters)
        entry = self._live(ref)
        table = self._require()
        got = (table.search().where(f"entry_id = {_sql_str(entry.id)} AND tier = {TIER_FRONT}")
               .select(["vector"]).limit(1).to_arrow())
        if not got.num_rows:
            raise NotFound(f"Entry {entry.id} has no text in the index, so there is nothing to compare.",
                           "Run `brutal-scholar index sync`, or pick an entry that has a title or an abstract.")
        where = flt.where(base=f"tier <= {TIER_INTRO} AND entry_id != {_sql_str(entry.id)}")
        return self._vector_hits(table, got.column("vector")[0].as_py(), where, k, "like")
