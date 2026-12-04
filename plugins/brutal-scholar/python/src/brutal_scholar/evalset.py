"""Scoring a retrieval query set against the index. WORKSTREAM E owns this file.

The acceptance set is the bake-off's 40 queries (evals/retrieval/queries.json).
Each query names its target paper by a key: "arxiv:<id>", "acl:<id>", "doi:<doi>"
or "hash:<first 16 hex of the file's sha1>". `entry_id_keys` rebuilds those keys
from an entry alone, so the product needs no test-only behaviour to be scored.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Iterable

from .model import Entry

# The bake-off's ACL Anthology pattern for a file stem, e.g. 2025.acl-long.12
ACL_STEM = re.compile(r"^(\d{4}\.[a-z0-9\-]+\.\d+)$", re.I)
HASH_LEN = 16


def metrics(ranks: Iterable[int | None]) -> dict:
    """Recall at 1, 5 and 10 and the mean reciprocal rank. A rank is 1-based; None means not found."""
    ranks = list(ranks)
    n = len(ranks)
    if n == 0:
        return {"n": 0, "R@1": 0.0, "R@5": 0.0, "R@10": 0.0, "MRR": 0.0}

    def rec(k: int) -> float:
        return sum(1 for r in ranks if r is not None and r <= k) / n
    mrr = sum(1.0 / r for r in ranks if r) / n
    return {"n": n, "R@1": round(rec(1), 3), "R@5": round(rec(5), 3), "R@10": round(rec(10), 3), "MRR": round(mrr, 3)}


def entry_id_keys(entry: Entry) -> set[str]:
    """The bake-off keys this entry answers to.

    From the identifiers: arxiv:<id>, doi:<doi, lower case> (also each alternative
    DOI), acl:<id>. From each file: hash:<sha1[:16]>, and acl:<file stem> when the
    stem is an ACL Anthology id (that is how the bake-off found ACL ids).
    """
    keys: set[str] = set()
    ids = entry.ids
    if ids.arxiv:
        keys.add("arxiv:" + ids.arxiv)
    for doi in [ids.doi, *(ids.alt_dois or [])]:
        if doi:
            keys.add("doi:" + doi.lower())
    if ids.acl:
        keys.add("acl:" + ids.acl)
    for f in entry.files:
        if f.sha1:
            keys.add("hash:" + f.sha1[:HASH_LEN])
        stem = PurePosixPath((f.path or "").replace("\\", "/")).stem
        m = ACL_STEM.match(stem)
        if m:
            keys.add("acl:" + m.group(1))
            keys.add("acl:" + m.group(1).lower())
    return keys


def build_id_map(store) -> dict[str, set[str]]:
    """entry id -> its keys, for every live entry in the store."""
    return {e.id: entry_id_keys(e) for e in store.iter_entries() if not e.merged_into}


def uncovered(queries: list[dict], id_map: dict[str, set[str]]) -> list[dict]:
    """Queries none of whose targets maps to an entry: [{"id", "targets"}]."""
    known = set().union(*id_map.values()) if id_map else set()
    return [{"id": q["id"], "targets": list(q["targets"])} for q in queries if not set(q["targets"]) & known]


def run_queries(index, queries: list[dict], id_map: dict[str, set[str]], k: int = 10) -> list[int | None]:
    """Each query's rank of the first hit that is one of its targets (1-based), or None when
    no target is in the top k. `id_map` is entry id -> keys (see `build_id_map`)."""
    ranks: list[int | None] = []
    for q in queries:
        targets = set(q["targets"])
        hits = index.search(q["query"], k=k)
        ranks.append(next((i + 1 for i, h in enumerate(hits) if id_map.get(h.entry_id, set()) & targets), None))
    return ranks
