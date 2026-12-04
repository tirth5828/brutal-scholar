"""Ingest: folders in, entries out. WORKSTREAM G owns this file.

scan -> identify -> (resolve) -> store -> text -> index. Phase 0 is the plain
loop; workstream G adds the journal, resume after a kill, quarantine answers
that become rules, and kind-from-author-identity.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .config import Config
from .contracts import TEXT_KEY_LEN
from .fsutil import append_jsonl, read_jsonl
from .identity import IdentityIndex, normalise_ids
from .index import Index
from .localbib import LocalBib
from .model import Entry, FileRef, now_iso
from .paths import DataPaths
from .resolve import apply_resolved, resolve
from .scan import iter_candidates, probe_pdf
from .store import Store
from .text import front, pages_to_markdown


def ingest(paths: DataPaths, roots: list[Path], *, offline: bool = True, config: Config | None = None,
           progress: Callable[[str], None] | None = None, sync_index: bool = True) -> dict:
    config = config or Config()
    paths.ensure()
    store = Store(paths)
    ident = IdentityIndex(store)
    localbib = LocalBib(config.bib_files)
    say = progress or (lambda _msg: None)
    counts = {"pdf": 0, "new": 0, "attached": 0, "known": 0, "personal": 0, "not_paper": 0,
              "unsure": 0, "unreadable": 0}
    skipped_before = {r["path"] for r in read_jsonl(paths.skip_list)}
    quarantined_before = {r["path"] for r in read_jsonl(paths.quarantine)}
    for cand in iter_candidates(roots):
        counts["pdf"] += 1
        if cand.name_verdict == "personal":
            counts["personal"] += 1
            if cand.path not in skipped_before:      # path and reason only; the file is never opened
                append_jsonl(paths.skip_list, {"path": cand.path, "reason": "file name looks personal", "at": now_iso()})
            continue
        if ident.find(path=cand.path) and _unchanged(store, ident, cand):
            counts["known"] += 1
            continue
        probe = probe_pdf(cand.path, cand)
        if probe.verdict == "personal":
            counts["personal"] += 1
            if cand.path not in skipped_before:
                append_jsonl(paths.skip_list, {"path": cand.path, "reason": probe.reasons[0], "at": now_iso()})
            continue
        if probe.verdict in ("not-paper", "unreadable"):
            counts["not_paper" if probe.verdict == "not-paper" else "unreadable"] += 1
            continue
        if probe.verdict == "unsure":
            counts["unsure"] += 1
            if cand.path not in quarantined_before:
                append_jsonl(paths.quarantine, {"path": cand.path, "sha1": probe.sha1, "guess": "unsure",
                                                "reasons": probe.reasons, "at": now_iso()})
            continue
        ids = normalise_ids(probe.ids)
        fref = FileRef(path=probe.path, sha1=probe.sha1, size=probe.size, mtime_ns=probe.mtime_ns,
                       pages=probe.n_pages, arxiv_version=probe.arxiv_version)
        match = ident.find(ids, sha1=probe.sha1, path=probe.path)
        if match:
            entry = store.attach_file(match.entry_id, fref)
            counts["attached"] += 1
        else:
            entry = Entry(kind="reference", ids=ids, title=probe.title, title_source=probe.title_source,
                          files=[fref], provenance={"title": probe.title_source})
            entry = apply_resolved(entry, resolve(entry, config=config, offline=True, localbib=localbib))
            md = pages_to_markdown(probe.pages or [])
            if not entry.abstract:
                fr = front(md)
                if fr.abstract:
                    entry.abstract = fr.abstract
                    entry.provenance["abstract"] = "pypdf"
            entry = store.create(entry)
            counts["new"] += 1
        store.write_text(entry.id, probe.sha1[:TEXT_KEY_LEN], "pypdf", pages_to_markdown(probe.pages or []))
        ident.add(entry)
        if (counts["new"] + counts["attached"]) % 25 == 0:
            say(f"{counts['new'] + counts['attached']} papers in, {counts['pdf']} PDFs seen")
    report = dict(counts)
    if sync_index:
        say("building the search index")
        from dataclasses import asdict
        report["index"] = asdict(Index(paths, store).sync())
    return report


def _unchanged(store: Store, ident: IdentityIndex, cand) -> bool:
    m = ident.find(path=cand.path)
    if not m:
        return False
    for f in store.get(m.entry_id).files:
        if f.path.casefold() == cand.path.casefold():
            return f.size == cand.size and f.mtime_ns == cand.mtime_ns
    return False
