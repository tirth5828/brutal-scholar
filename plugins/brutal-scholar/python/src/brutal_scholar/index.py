"""The search index: a rebuildable cache over the plain files (ADR 0002). WORKSTREAM E owns this file.

One LanceDB table, `chunks`. No ANN index: at library scale a flat scan is exact
and takes milliseconds. `Index.sync()` is the only write path; it compares each
entry's fingerprint with the table and rewrites only what changed.

API facts checked against lancedb 0.42.1 on 2026-12-04:
  * `.where()` prefilters by default; `.distance_type("cosine")` sets the metric;
  * `table.search().select([...]).limit(n).to_arrow()` is a cheap column scan;
  * `create_fts_index("text", replace=True)` builds the native full-text index, and a
    row added afterwards is found without `optimize()` (we still optimize after a sync).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from dataclasses import asdict

from .contracts import (ABSTRACT_MIN_FOR_STANDALONE, CHUNK_MAX, CHUNK_MIN_CHARS, CHUNK_SIZE, EMBED_DIM,
                        INTRO_FALLBACK_CHARS, RECIPE, TIER_FRONT, TIER_INTRO, Embedder)
from .errors import IndexStale, UsageError
from .fsutil import read_json, write_json_atomic
from .model import Entry, Hit, Row, SyncReport
from .paths import DataPaths
from .text import front

TABLE = "chunks"
_BATCH = 400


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
    title = entry.title or ""
    doc = (title + ". " + abstract) if title else abstract
    if not doc.strip():
        return []
    common = dict(entry_id=entry.id, kind=entry.kind, year=int(entry.year or 0), venue=entry.venue or "",
                  projects_s=("|" + "|".join(entry.projects) + "|") if entry.projects else "")
    rows = [Row(row_id=f"{entry.id}:{TIER_FRONT}:0", tier=TIER_FRONT, ord=0, text=doc, **common)]
    for i, piece in enumerate(intro_chunks(intro)):
        rows.append(Row(row_id=f"{entry.id}:{TIER_INTRO}:{i}", tier=TIER_INTRO, ord=i, text=piece, **common))
    return rows


def _fingerprint(rows: list[Row], embedder_fp: str) -> str:
    payload = json.dumps([[r.tier, r.ord, r.text, r.kind, r.year, r.venue, r.projects_s] for r in rows],
                         ensure_ascii=False)
    return hashlib.sha1((embedder_fp + "\n" + RECIPE + "\n" + payload).encode("utf-8")).hexdigest()[:20]


def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def build_where(filters: dict | None, base: str | None = None) -> str | None:
    """Filters: kind, year ("2021" or "2019-2023"), venue (substring), project."""
    parts = [base] if base else []
    f = filters or {}
    if f.get("kind"):
        kinds = f["kind"] if isinstance(f["kind"], (list, tuple)) else [f["kind"]]
        parts.append("kind IN (" + ", ".join(_sql_str(k) for k in kinds) + ")")
    if f.get("year"):
        m = re.fullmatch(r"\s*(\d{4})\s*(?:-\s*(\d{4}))?\s*", str(f["year"]))
        if not m:
            raise UsageError(f"Bad --year {f['year']!r}.", "Use a year (2021) or a range (2019-2023).")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        parts.append(f"year >= {lo} AND year <= {hi}")
    if f.get("venue"):
        parts.append("lower(venue) LIKE " + _sql_str("%" + str(f["venue"]).lower().replace("%", "") + "%"))
    if f.get("project"):
        parts.append("projects_s LIKE " + _sql_str("%|" + str(f["project"]).replace("%", "") + "|%"))
    return " AND ".join(f"({p})" for p in parts) if parts else None


class Index:
    def __init__(self, paths: DataPaths, store, embedder: Embedder | None = None):
        self.paths = paths
        self.store = store
        self._embedder = embedder
        self._db = None

    # -- plumbing --------------------------------------------------------------
    @property
    def embedder(self) -> Embedder:
        if self._embedder is None:
            from .embed import get_embedder
            self._embedder = get_embedder()
        return self._embedder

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
        db = self._connect()
        return db.open_table(TABLE) if TABLE in db.table_names() else None

    def _stamp(self) -> dict:
        return {"recipe": RECIPE, "embedder": self.embedder.fingerprint, "dim": EMBED_DIM}

    def _manifest_ok(self) -> bool:
        m = read_json(self.paths.index_manifest, default=None)
        s = self._stamp()
        return bool(m) and all(m.get(k) == v for k, v in s.items())

    @staticmethod
    def _schema():
        import pyarrow as pa
        return pa.schema([
            ("row_id", pa.string()), ("entry_id", pa.string()), ("tier", pa.int8()), ("ord", pa.int32()),
            ("text", pa.string()), ("kind", pa.string()), ("year", pa.int32()), ("venue", pa.string()),
            ("projects_s", pa.string()), ("page", pa.int32()), ("section", pa.string()),
            ("entry_fp", pa.string()), ("vector", pa.list_(pa.float32(), EMBED_DIM)),
        ])

    # -- write path ------------------------------------------------------------
    def drop(self) -> None:
        self._db = None
        shutil.rmtree(self.paths.index, ignore_errors=True)

    def sync(self) -> SyncReport:
        """Make the table match the plain files. Idempotent; safe to rerun after a crash."""
        t0 = time.time()
        report = SyncReport()
        if not self._manifest_ok() and self.paths.index_manifest.exists():
            self.drop()                       # a different model or recipe: rebuild from plain files
            report.rebuilt = True
        fp_embed = self.embedder.fingerprint
        desired: dict[str, tuple[str, list[Row]]] = {}
        for entry in self.store.iter_entries():
            # The recipe was measured on pypdf text, so the front and intro rows use it when it exists.
            ref = self.store.text_for(entry.id, "pypdf") or self.store.best_text(entry.id)
            rows = index_rows(entry, ref.markdown if ref else None)
            if rows:
                desired[entry.id] = (_fingerprint(rows, fp_embed), rows)
        table = self._table()
        existing: dict[str, str] = {}
        if table is not None:
            scan = table.search().select(["entry_id", "entry_fp"]).limit(10_000_000).to_arrow()
            existing = dict(zip(scan.column("entry_id").to_pylist(), scan.column("entry_fp").to_pylist()))
        stale = [eid for eid, fp in existing.items() if eid not in desired or desired[eid][0] != fp]
        fresh = [eid for eid, (fp, _) in desired.items() if existing.get(eid) != fp]
        report.unchanged = len(desired) - len(fresh)
        report.removed = len([e for e in stale if e not in desired])
        report.added = len(fresh)
        if table is not None:
            for i in range(0, len(stale), _BATCH):
                table.delete("entry_id IN (" + ", ".join(_sql_str(e) for e in stale[i:i + _BATCH]) + ")")
        if fresh:
            rows = [(desired[eid][0], r) for eid in fresh for r in desired[eid][1]]
            vectors = self.embedder.docs([r.text for _, r in rows])
            records = [{**asdict(r), "entry_fp": fp, "vector": vectors[i].tolist()} for i, (fp, r) in enumerate(rows)]
            if table is None:
                table = self._connect().create_table(TABLE, data=records, schema=self._schema())
            else:
                for i in range(0, len(records), 5000):
                    table.add(records[i:i + 5000])
        if table is not None and (fresh or stale):
            try:
                table.create_fts_index("text", replace=True)
                table.optimize()
            except Exception:       # the full-text index is a convenience; vector search still works
                pass
        report.rows = table.count_rows() if table is not None else 0
        report.seconds = round(time.time() - t0, 2)
        write_json_atomic(self.paths.index_manifest, {**self._stamp(), "entries": len(desired), "rows": report.rows})
        return report

    # -- read path -------------------------------------------------------------
    def status(self) -> dict:
        m = read_json(self.paths.index_manifest, default=None)
        table = self._table() if self._lance_dir.exists() else None
        return {"present": table is not None, "fresh": self._manifest_ok() and table is not None,
                "manifest": m, "rows": table.count_rows() if table is not None else 0}

    def _require(self):
        table = self._table() if self._lance_dir.exists() else None
        if table is None or not self._manifest_ok():
            raise IndexStale()
        return table

    def search(self, query: str, k: int = 10, filters: dict | None = None, mode: str = "vector") -> list[Hit]:
        """Papers, best first. vector: best cosine over each paper's front and intro rows.
        exact: full-text match on the same rows. The two are never fused (the bake-off showed fusion hurts)."""
        table = self._require()
        where = build_where(filters, base=f"tier <= {TIER_INTRO}")
        fetch = max(200, 8 * k)
        if mode == "vector":
            qv = self.embedder.queries([query])[0]
            raw = table.search(qv.tolist()).distance_type("cosine").where(where).limit(fetch).to_list()
            scored = [(1.0 - float(r["_distance"]), r) for r in raw]
        elif mode == "exact":
            raw = table.search(query, query_type="fts").where(where).limit(fetch).to_list()
            scored = [(float(r["_score"]), r) for r in raw]
        else:
            raise UsageError(f"Unknown search mode {mode!r}.", "Use vector or exact.")
        best: dict[str, tuple[float, dict]] = {}
        for score, r in scored:
            cur = best.get(r["entry_id"])
            if cur is None or score > cur[0]:
                best[r["entry_id"]] = (score, r)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))[:k]
        return [Hit(entry_id=eid, score=round(score, 4), tier=int(r["tier"]), text=r["text"], mode=mode)
                for eid, (score, r) in ranked]
