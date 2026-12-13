"""The entry store: plain files are the source of truth (ADR 0002). WORKSTREAM A owns this file.

library/<slug>/entry.md        YAML front matter (model.Entry) + the researcher's notes as the body
library/<slug>/text/<key>.<parser>.md
.cache/library-map.jsonl       entry id -> slug; a cache, never the truth: every hit is checked
                               against the entry.md it points at, and a miss rescans the library
.cache/entries.jsonl           parsed entries for a full pass; a cache too: an entry is taken from
                               it only while its entry.md has the same size and modification time

Store(paths)
    get(ref) / get_raw(ref)          by id or slug; `get` follows a merge redirect, `get_raw` does not
    iter_entries(include_merged)     every entry in slug order; tombstones only when asked
    entry_dir(ref)                   the entry's folder (after any redirect)
    create(entry) / update(entry)    update writes nothing when nothing changed
    attach_file(id, FileRef)         one record per copy of the paper
    detach_file(id, sha1_or_path)    drop a file's record and the text extracted from it
    merge(keep_id, drop_id)          fold one entry into another, leaving a tombstone
    delete(id, force=False)          remove an entry's folder for good (the privacy purge; nothing else deletes)
    set_field(ref, field, value)     status | kind | project (+name / -name) | note; also
    set_status, set_kind, add_project, remove_project, add_note
    write_text, text_for, best_text  extracted text per file and parser

Rules this module keeps:

* The body of entry.md is the researcher's text and round-trips byte for byte.
* Front-matter keys this version does not know (written by a newer one) are kept on rewrite.
* Every write is atomic: a failed write leaves the old file as it was.
* A slug is ASCII, at most SLUG_MAX characters, never a Windows reserved name, unique
  without regard to case, never ends in a one- or two-letter piece of a cut or garbled
  word, and never changes once assigned.
* A merged entry leaves a tombstone (`merged_into`), and `get` follows it to the survivor.
* The researcher's own files are never opened, moved or deleted here: an entry only records them.
* A field the researcher sets by hand (set_status, set_kind, add_project, ...) gets provenance
  "user": the resolver never overwrites a field marked so.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import fields
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

import yaml

from .contracts import PARSER_PREFERENCE, TEXT_KEY_LEN
from .errors import BSError, NotFound, UsageError
from .fsutil import append_jsonl, read_text, remove, remove_tree, write_text_atomic
from .identity import ascii_fold, family_name
from .model import (KINDS, READING_STATUSES, Author, Entry, FileRef, Ids, OpenAccess, TextRef, now_iso)
from .paths import DataPaths

_RESERVED = {"con", "prn", "aux", "nul", "conin$", "conout$",
             *(f"com{i}" for i in range(0, 10)), *(f"lpt{i}" for i in range(0, 10))}
SLUG_MAX = 48
SETTABLE_FIELDS = ("status", "kind", "project", "note")
PROJECT_MAX = 80

_FENCE = re.compile(r"^---[ \t]*$", re.M)
_PLAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]*")     # a reference that may be tried as a folder name
_SURROGATE = re.compile("[\ud800-\udfff]")
_UPDATED_LINE = re.compile(r"^updated:.*\n", re.M)
_PEEK = {name: re.compile(rf"^{name}:[ \t]*(.*?)[ \t]*$", re.M) for name in ("id", "merged_into")}
_DATE_HEADING = re.compile(r"^## (.+?)[ \t]*$", re.M)
# Safe loaders only: the libyaml one when PyYAML was built with it (about ten times faster), else the pure-Python one.
_YamlLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
RESCAN_EVERY = 1.0             # seconds between two rescans caused by unknown ids, in a long-lived process
RACY_NS = 3_000_000_000        # an entry.md younger than this is parsed again next time (coarse file timestamps)
SNAPSHOT_BATCH = 16            # the snapshot is rewritten once this many entries differ from it
_SNAPSHOT_HEADER = "brutal-scholar entries snapshot v1"

_ENTRY_FIELDS = frozenset(f.name for f in fields(Entry))
_NESTED = {"ids": frozenset(f.name for f in fields(Ids)), "oa": frozenset(f.name for f in fields(OpenAccess))}
_FILE_FIELDS = frozenset(f.name for f in fields(FileRef))
_AUTHOR_FIELDS = frozenset(f.name for f in fields(Author))
_STATUS_RANK = {s: i for i, s in enumerate(READING_STATUSES)}


def new_entry_id() -> str:
    return "e-" + uuid.uuid4().hex[:10]


# --- slugs ------------------------------------------------------------------------------

def _ascii_words(s: Any) -> list[str]:
    return re.findall(r"[a-z0-9]+", ascii_fold(str(s)).lower()) if s else []


def _fit(parts: list[str]) -> list[str]:
    """The leading parts that fit within SLUG_MAX joined by dashes, cut at a word boundary.
    A first part longer than SLUG_MAX on its own is cut to SLUG_MAX."""
    out: list[str] = []
    length = -1
    for word in parts:
        if length + 1 + len(word) > SLUG_MAX:
            if not out:
                out.append(word[:SLUG_MAX])
            break
        out.append(word)
        length += 1 + len(word)
    return out


def slugify(entry: Entry) -> str:
    """A readable, ASCII, Windows-safe folder name such as 2017-vaswani-attention-is-all-you.

    Year, the first author's family name, then the first five words of the title,
    cut at a word boundary so the whole stays within SLUG_MAX characters.

    The slug never ends in a title word of one or two characters while something of three or
    more stands before it: such a word is dropped. That covers a dangling "a" or "of" left by
    the five-word cut, and the pieces of words a small-caps title leaves behind (page 1 of a
    PDF can read "RandLoRA: Full-rank ..." as "RA: F", which once made `efficient-ra-f`).
    When every title word goes that way, "untitled" stands in for them, as for an empty title.
    A slug made only of short words keeps them: there is nothing better to name it by.
    Only new entries get the new form: a slug is a folder name and never changes once assigned.
    """
    head: list[str] = []
    if entry.year:
        head += _ascii_words(entry.year)[:1]
    if entry.authors:
        fam = family_name(entry.authors[0].name)
        if fam:
            head.append(fam)
    words = _ascii_words(entry.title)[:5] or ["untitled"]
    kept = _fit(head + words)
    titled = len(kept) - len(head)                  # title words that fit (none when the head filled it)
    while titled > 0 and len(kept[-1]) <= 2 and any(len(p) >= 3 for p in kept[:-1]):
        kept.pop()
        titled -= 1
        if titled == 0:                             # only fragments were there: no readable title
            kept = _fit(kept + ["untitled"])
    slug = "-".join(kept)
    if slug in _RESERVED:
        slug += "-entry"
    return slug


def _cut(slug: str, limit: int) -> str:
    """`slug` within `limit` characters. A cut that leaves one or two characters of a word drops them."""
    if len(slug) <= limit:
        return slug
    cut = slug[:limit]
    if slug[limit] != "-" and "-" in cut:
        rest, _, piece = cut.rpartition("-")
        if len(piece) <= 2 and rest.strip("-"):
            cut = rest
    return cut.rstrip("-")


def _file_key(sha1: Any, path: Any) -> tuple[str, str]:
    return str(sha1 or "").lower(), str(path or "").replace("\\", "/").casefold()


# --- entry.md ---------------------------------------------------------------------------

def _scrub(obj: Any) -> Any:
    """Lone surrogates (from broken PDF text) cannot be written as UTF-8: replace them."""
    if isinstance(obj, str):
        return obj if obj.isascii() else _SURROGATE.sub("�", obj)
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v) for v in obj]
    return obj


def _unknown_parts(meta: dict) -> dict:
    """The parts of a front matter this version has no field for, so a rewrite can keep them."""
    out: dict[str, Any] = {}
    top = {k: v for k, v in meta.items() if k not in _ENTRY_FIELDS}
    if top:
        out["top"] = top
    for key, names in _NESTED.items():
        sub = meta.get(key)
        if isinstance(sub, dict):
            extra = {k: v for k, v in sub.items() if k not in names}
            if extra:
                out[key] = extra
    per_file = {}
    for f in meta.get("files") or []:
        if isinstance(f, dict):
            extra = {k: v for k, v in f.items() if k not in _FILE_FIELDS}
            if extra:
                per_file[_file_key(f.get("sha1"), f.get("path"))] = extra
    if per_file:
        out["files"] = per_file
    per_author = {}
    for a in meta.get("authors") or []:
        if isinstance(a, dict):
            extra = {k: v for k, v in a.items() if k not in _AUTHOR_FIELDS}
            if extra:
                per_author[str(a.get("name"))] = extra
    if per_author:
        out["authors"] = per_author
    return out


def _apply_unknown(meta: dict, unknown: dict | None) -> dict:
    if not unknown:
        return meta
    for key, names in _NESTED.items():
        if isinstance(meta.get(key), dict):
            for k, v in (unknown.get(key) or {}).items():
                meta[key].setdefault(k, v)
    for f in meta.get("files") or []:
        for k, v in (unknown.get("files") or {}).get(_file_key(f.get("sha1"), f.get("path")), {}).items():
            f.setdefault(k, v)
    for a in meta.get("authors") or []:
        for k, v in (unknown.get("authors") or {}).get(str(a.get("name")), {}).items():
            a.setdefault(k, v)
    for k, v in (unknown.get("top") or {}).items():
        meta.setdefault(k, v)
    return meta


def _merge_unknown(base: dict | None, over: dict | None) -> dict:
    """Two sets of unknown parts as one; `over` wins where both hold the same key."""
    out: dict[str, Any] = {}
    for part in ("top", "ids", "oa"):
        merged = {**((base or {}).get(part) or {}), **((over or {}).get(part) or {})}
        if merged:
            out[part] = merged
    for part in ("files", "authors"):
        merged: dict = {}
        for src in (base, over):
            for key, extra in ((src or {}).get(part) or {}).items():
                merged[key] = {**merged.get(key, {}), **extra}
        if merged:
            out[part] = merged
    return out


def dump_entry(entry: Entry) -> str:
    """The text of entry.md: front matter between `---` lines, a blank line, then the body untouched."""
    meta = _apply_unknown(_scrub(entry.to_front_matter()), getattr(entry, "_unknown", None))
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000)
    if _FENCE.search(fm):          # never seen from safe_dump; a bare `---` line would end the front matter early
        fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=False, width=1000, default_style='"')
    body = _scrub(entry.body or "").replace("\r\n", "\n")
    return "---\n" + fm + "---\n" + ("\n" + body if body else "")


def _split(text: str) -> tuple[str, str]:
    """(front matter, body). The body is everything after the closing fence and one blank line."""
    text = text.replace("\r\n", "\n")
    if text.startswith("﻿"):
        text = text[1:]
    opening = _FENCE.match(text)
    closing = _FENCE.search(text, opening.end() + 1) if opening else None
    if not opening or not closing:
        raise ValueError("entry.md has no front matter")
    body = text[closing.end():]
    if body.startswith("\n"):       # the end of the fence line
        body = body[1:]
    if body.startswith("\n"):       # the blank line dump_entry writes before the body
        body = body[1:]
    return text[opening.end() + 1:closing.start()], body


def _load_yaml(fm: str) -> dict:
    try:
        meta = yaml.load(fm, Loader=_YamlLoader)
    except yaml.YAMLError:
        if _YamlLoader is yaml.SafeLoader:
            raise
        meta = yaml.safe_load(fm)   # the pure-Python loader accepts a little more than libyaml
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise ValueError("entry.md front matter is not a mapping")
    return meta


def _tidy(meta: dict) -> dict:
    """Forgive what a hand edit commonly does to the front matter."""
    for key in ("created", "updated", "touched"):
        v = meta.get(key)
        if isinstance(v, (datetime, date)):
            meta[key] = v.isoformat()          # an unquoted timestamp
        elif v is None and key in meta:
            meta[key] = ""
    for key in ("title", "title_source", "id", "slug"):
        if key in meta:
            meta[key] = "" if meta[key] is None else str(meta[key])
    for key in ("projects", "ideas"):
        if key in meta:
            meta[key] = [str(x) for x in (meta[key] or [])]
    if isinstance(meta.get("year"), str) and meta["year"].strip().isdigit():
        meta["year"] = int(meta["year"].strip())
    if meta.get("provenance") is None and "provenance" in meta:
        meta["provenance"] = {}
    if isinstance(meta.get("ids"), dict) and meta["ids"].get("alt_dois") is None and "alt_dois" in meta["ids"]:
        meta["ids"]["alt_dois"] = []
    return meta


def _parse_text(text: str) -> tuple[dict, str]:
    """(front matter as a plain dict, body) of an entry.md."""
    fm, body = _split(text)
    return _tidy(_load_yaml(fm)), body


def _build(meta: dict, body: str) -> Entry:
    entry = Entry.from_front_matter(meta, body)
    unknown = _unknown_parts(meta)
    if unknown:
        entry._unknown = unknown    # not a model field: carried so dump_entry can write it back
    return entry


def load_entry(text: str) -> Entry:
    return _build(*_parse_text(text))


def _peek(text: str) -> tuple[str | None, str | None]:
    """(id, merged_into) from an entry.md without parsing the whole front matter."""
    fm, _ = _split(text)
    found: list[str | None] = []
    for name in ("id", "merged_into"):
        m = _PEEK[name].search(fm)
        raw = m.group(1) if m else ""
        if raw in ("", "null", "Null", "NULL", "~"):
            found.append(None)
        elif raw[0] in "'\"!&*|>[{#":             # quoted or otherwise not a plain word: let YAML read the line
            value = yaml.safe_load(f"v: {raw}").get("v")
            found.append(None if value is None else str(value))
        else:
            found.append(raw)
    return found[0], found[1]


def _snapshot_json(meta: dict, body: str) -> str | None:
    """One entry as a line of JSON for the snapshot; None when JSON cannot hold it exactly."""
    try:
        line = json.dumps({"meta": meta, "body": body})
        return line if json.loads(line) == {"meta": meta, "body": body} else None
    except (TypeError, ValueError):
        return None


def _today() -> str:
    return datetime.now().date().isoformat()


def _append_section(body: str, heading: str, text: str) -> str:
    """`body` with `text` under `## heading`; a section already ending the body is continued."""
    body = (body or "").rstrip()
    text = text.strip()
    headings = _DATE_HEADING.findall(body)
    if headings and headings[-1] == heading:
        return f"{body}\n\n{text}\n"
    return (body + "\n\n" if body else "") + f"## {heading}\n\n{text}\n"


class Store:
    def __init__(self, paths: DataPaths):
        self.paths = paths
        self.skipped: list[str] = []          # folders whose entry.md could not be read in the last full pass
        self._slug_by_id: dict[str, str] | None = None
        self._names: dict[str, str] | None = None     # folder name, casefolded -> as it is on disk
        self._next_suffix: dict[str, int] = {}
        self._scanned_at: float | None = None # when this process last rebuilt the id map from the files
        self._generation = 0

    # -- the id -> slug map ----------------------------------------------------
    @property
    def _map_file(self) -> Path:
        return self.paths.library_map

    def _cached_map(self) -> dict[str, str]:
        cached: dict[str, str] = {}
        try:
            for line in read_text(self._map_file).splitlines():
                try:
                    rec = json.loads(line)
                    slug = str(rec["slug"])
                    if os.path.basename(slug) == slug and slug not in ("", ".", ".."):   # a folder name, never a path
                        cached[str(rec["id"])] = slug
                except Exception:
                    continue                  # a torn last line
        except (OSError, UnicodeError):
            pass
        return cached

    def _map(self) -> dict[str, str]:
        if self._slug_by_id is None:
            cached = self._cached_map()
            if cached:
                self._slug_by_id = cached
            else:
                self._rescan()
        return self._slug_by_id

    def _folder_names(self, refresh: bool = False) -> dict[str, str]:
        if self._names is None or refresh:
            try:
                self._names = {e.name.casefold(): e.name for e in os.scandir(self.paths.library)}
            except OSError:
                self._names = {}
        return self._names

    def _rescan(self) -> None:
        """Rebuild the id map from the files (a peek at each entry.md, not a full parse)."""
        found: dict[str, str] = {}
        for name in sorted(self._folder_names(refresh=True).values()):
            try:
                entry_id, _ = _peek(read_text(self.paths.library / name / "entry.md"))
            except Exception:
                continue
            if entry_id:
                found.setdefault(entry_id, name)
        self._adopt(found)

    def _adopt(self, found: dict[str, str]) -> None:
        changed = found != (self._cached_map() if self._slug_by_id is None else self._slug_by_id)
        self._slug_by_id = found
        self._scanned_at = time.monotonic()
        if changed and (found or self._map_file.exists()):
            try:
                write_text_atomic(self._map_file, "".join(
                    json.dumps({"id": i, "slug": s}) + "\n" for i, s in found.items()))
            except (OSError, ValueError):
                pass                          # a cache: the next process rescans

    def _remember(self, entry_id: str, slug: str) -> None:
        self._map()[entry_id] = slug
        self._generation += 1
        try:
            append_jsonl(self._map_file, {"id": entry_id, "slug": slug})
        except (OSError, ValueError):
            pass

    # -- reading ---------------------------------------------------------------
    def _finish(self, slug: str, entry: Entry) -> Entry:
        if not entry.id:
            raise ValueError("entry.md has no id")
        entry.slug = slug                     # the folder is the truth, whatever the front matter says
        return entry

    def _parse(self, slug: str, text: str) -> Entry:
        return self._finish(slug, load_entry(text))

    def _read(self, slug: str) -> tuple[Entry, str] | None:
        """The entry in one folder and the text it was read from; None when the folder holds none."""
        path = self.paths.library / slug / "entry.md"
        try:
            text = read_text(path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        try:
            return self._parse(slug, text), text
        except Exception as exc:
            raise BSError(f"The entry file {path} cannot be read: {exc}",
                          "Open it and repair the front matter: it starts and ends with a line of three dashes "
                          "and holds valid YAML with an `id`.", code="ENTRY_UNREADABLE") from exc

    def _locate(self, ref: str) -> tuple[Entry, str]:
        """The entry a reference names, with no redirect followed: by id first, then by slug."""
        ref = str(ref or "").strip()
        if ref:
            slug = self._map().get(ref)
            if slug:
                try:
                    hit = self._read(slug)
                except BSError:
                    hit = None
                if hit and hit[0].id == ref:
                    return hit
            names = self._folder_names()
            real = names.get(ref.casefold())
            if real is None and _PLAIN_NAME.fullmatch(ref) and (self.paths.library / ref / "entry.md").is_file():
                real = self._folder_names(refresh=True).get(ref.casefold())    # a folder made after the listing
            if real:
                hit = self._read(real)
                if hit:
                    return hit
            # Our map may be behind the files: another run appends what it creates to the cached map,
            # and a rescan catches everything else (a renamed or copied-in folder).
            later = self._cached_map().get(ref)
            if later and later != slug:
                try:
                    hit = self._read(later)
                except BSError:
                    hit = None
                if hit and hit[0].id == ref:
                    self._slug_by_id[ref] = later
                    self._folder_names()[later.casefold()] = later
                    return hit
            if self._scanned_at is None or time.monotonic() - self._scanned_at > RESCAN_EVERY:
                self._rescan()
                slug = self._slug_by_id.get(ref)
                hit = self._read(slug) if slug else None
                if hit and hit[0].id == ref:
                    return hit
        raise NotFound(f"No entry {ref!r} in the library.", "List entries with `brutal-scholar entry list`.")

    def _dir(self, ref: str) -> Path:
        """The folder of exactly this entry (a tombstone's own folder, not its survivor's)."""
        return self.paths.library / self._locate(ref)[0].slug

    def get_raw(self, ref: str) -> Entry:
        """By entry id or slug, without following `merged_into`: a tombstone comes back as itself."""
        return self._locate(ref)[0]

    def get(self, ref: str) -> Entry:
        """By entry id or by slug. A merged entry answers with the entry that survived the merge."""
        entry = self._locate(ref)[0]
        seen = {entry.id}
        while entry.merged_into:
            try:
                nxt = self._locate(entry.merged_into)[0]
            except NotFound:
                raise NotFound(f"Entry {entry.id} was merged into {entry.merged_into}, which is not in the library.",
                               f"Restore the folder of {entry.merged_into}, or remove `merged_into` from "
                               f"{self.paths.library / entry.slug / 'entry.md'}.") from None
            if nxt.id in seen:
                raise BSError(f"The entries {sorted(seen)} redirect to each other.",
                              "Remove `merged_into` from the entry.md of the one to keep.", code="MERGE_LOOP")
            seen.add(nxt.id)
            entry = nxt
        return entry

    def entry_dir(self, ref: str) -> Path:
        """The folder of the entry a reference resolves to (after any redirect)."""
        return self.paths.library / self.get(ref).slug

    def iter_entries(self, include_merged: bool = False) -> Iterator[Entry]:
        """Every entry, in slug order. Tombstones left by a merge are skipped unless asked for."""
        generation = self._generation
        seen: dict[str, str] = {}
        skipped: list[str] = []
        snapshot = self._load_snapshot()
        current: dict[str, tuple[int, int, str]] = {}
        now_ns = time.time_ns()
        for name in sorted(self._folder_names(refresh=True).values()):
            path = self.paths.library / name / "entry.md"
            try:
                st = os.stat(path)
            except OSError:
                continue                      # not an entry folder
            entry = None
            known = snapshot.get(name)
            if known and known[0] == st.st_mtime_ns and known[1] == st.st_size:
                try:                          # unchanged since the snapshot: no need to open or parse the file
                    data = json.loads(known[2])
                    entry = self._finish(name, _build(data["meta"], data["body"]))
                    current[name] = known
                except Exception:
                    entry = None
            if entry is None:
                try:
                    text = read_text(path)
                except (FileNotFoundError, NotADirectoryError):
                    continue
                except (OSError, UnicodeError):
                    skipped.append(name)
                    continue
                try:
                    meta, body = _parse_text(text)
                    # A file written moments ago could change again without its timestamp moving: not kept yet.
                    settled = now_ns - st.st_mtime_ns > RACY_NS and "\t" not in name
                    line = _snapshot_json(meta, body) if settled else None
                    entry = self._finish(name, _build(meta, body))
                except Exception:
                    skipped.append(name)
                    continue
                if line:
                    current[name] = (st.st_mtime_ns, st.st_size, line)
            seen.setdefault(entry.id, name)
            if entry.merged_into and not include_merged:
                continue
            yield entry
        self.skipped = skipped
        self._save_snapshot(snapshot, current)
        if generation == self._generation:    # a full pass is also a fresh id map
            self._adopt(seen)

    # -- the snapshot: parsed entries, so a full pass need not parse 5,000 files ----
    @property
    def _snapshot_file(self) -> Path:
        return self.paths.entries_cache

    def _load_snapshot(self) -> dict[str, tuple[int, int, str]]:
        """slug -> (mtime_ns and size of the entry.md it was read from, the entry as JSON)."""
        out: dict[str, tuple[int, int, str]] = {}
        try:
            lines = read_text(self._snapshot_file).split("\n")
        except (OSError, UnicodeError):
            return out
        if lines[0] != _SNAPSHOT_HEADER:
            return out                        # written by another version: rebuilt on this pass
        for line in lines[1:]:
            parts = line.split("\t", 3)
            if len(parts) == 4:
                try:
                    out[parts[0]] = (int(parts[1]), int(parts[2]), parts[3])
                except ValueError:
                    continue
        return out

    def _save_snapshot(self, before: dict, after: dict) -> None:
        changed = sum(1 for k, v in after.items() if before.get(k) != v) + sum(1 for k in before if k not in after)
        if changed < min(SNAPSHOT_BATCH, max(1, len(after))):
            return                            # a few changed entries are cheaper to parse again than to rewrite for
        try:
            write_text_atomic(self._snapshot_file, _SNAPSHOT_HEADER + "\n" + "".join(
                f"{slug}\t{mtime}\t{size}\t{line}\n" for slug, (mtime, size, line) in after.items()))
        except (OSError, ValueError):
            pass

    # -- writes (plain files first, always) ------------------------------------
    def _write(self, path: Path, text: str) -> None:
        write_text_atomic(path, text)         # removes its own temp file when the write fails

    def _claim_slug(self, base: str) -> str:
        """A free folder name for `base`, taken by creating the folder (so two processes cannot share one)."""
        names = self._folder_names()
        self.paths.library.mkdir(parents=True, exist_ok=True)
        n = self._next_suffix.get(base, 1)
        while True:
            suffix = "" if n == 1 else f"-{n}"
            slug = _cut(base, SLUG_MAX - len(suffix)) + suffix
            n += 1
            if slug.casefold() in names:
                continue
            try:
                os.mkdir(self.paths.library / slug)
            except FileExistsError:
                names[slug.casefold()] = slug
                continue
            names[slug.casefold()] = slug
            self._next_suffix[base] = n
            return slug

    def create(self, entry: Entry) -> Entry:
        if entry.id:
            known = self._map().get(entry.id)
            try:
                clash = known and self._read(known)
            except BSError:
                clash = None
            if clash and clash[0].id == entry.id:
                raise BSError(f"An entry with the id {entry.id} already exists ({known}).",
                              "Change it with Store.update, or create the new entry without an id.",
                              code="ENTRY_EXISTS")
        entry.id = entry.id or new_entry_id()
        now = now_iso()
        entry.created = entry.created or now
        entry.updated = now
        slug = self._claim_slug(slugify(entry))
        entry.slug = slug
        folder = self.paths.library / slug
        try:
            self._write(folder / "entry.md", dump_entry(entry))
        except BaseException:
            self._folder_names().pop(slug.casefold(), None)
            try:
                os.rmdir(folder)
            except OSError:
                pass
            raise
        self._remember(entry.id, slug)
        return entry

    def update(self, entry: Entry) -> Entry:
        """Write an entry back. Nothing is written when nothing but the `updated` stamp would change."""
        old, old_text = self._locate(entry.id)
        if old.merged_into and not entry.merged_into:
            raise BSError(f"Entry {entry.id} was merged into {old.merged_into}; it can no longer be changed.",
                          f"Change {old.merged_into} instead (Store.get follows the redirect).", code="ENTRY_MERGED")
        entry.slug = old.slug
        unknown = _merge_unknown(getattr(old, "_unknown", None), getattr(entry, "_unknown", None))
        if unknown:
            entry._unknown = unknown
        entry.updated = now_iso()
        text = dump_entry(entry)
        if _UPDATED_LINE.sub("", text, count=1) == _UPDATED_LINE.sub("", old_text, count=1):
            entry.updated = old.updated
            return entry
        self._write(self.paths.library / old.slug / "entry.md", text)
        return entry

    def attach_file(self, entry_id: str, file: FileRef) -> Entry:
        """Record one copy of the paper on its entry.

        The same bytes at the same path update the record in place (flags the
        researcher set are kept). New bytes at a path already recorded are a new
        record, and the older record of that path is marked missing, since the
        path no longer holds those bytes. A record of the same bytes elsewhere
        is left alone. No file is opened or checked here.
        """
        entry = self.get(entry_id)
        file.path = str(file.path).replace("\\", "/")
        sha1, path = _file_key(file.sha1, file.path)
        same = None
        for i, f in enumerate(entry.files):
            f_sha1, f_path = _file_key(f.sha1, f.path)
            if f_path != path:
                continue
            if f_sha1 == sha1:
                same = i
            elif not file.missing:
                f.missing = True
        if same is None:
            entry.files.append(file)
        else:
            old = entry.files[same]
            file.read, file.cited = file.read or old.read, file.cited or old.cited
            file.pages = file.pages if file.pages is not None else old.pages
            file.arxiv_version = file.arxiv_version or old.arxiv_version
            entry.files[same] = file
        return self.update(entry)

    def detach_file(self, entry_id: str, sha1_or_path: str) -> Entry:
        """Drop a file's record from its entry, and the text that was extracted from that file.

        `sha1_or_path` is a file's SHA-1 or its path; every record it names goes
        (the same bytes may be recorded at two paths, and one path may hold an
        older, missing version beside the current one). The text files of a hash
        are removed once no remaining record has that hash. The researcher's own
        file is not touched. NotFound when the entry records no such file.
        """
        entry = self.get(entry_id)
        sha1, path = _file_key(sha1_or_path, sha1_or_path)
        gone = [f for f in entry.files if sha1 == _file_key(f.sha1, f.path)[0] or path == _file_key(f.sha1, f.path)[1]]
        if not gone:
            raise NotFound(f"Entry {entry.id} records no file {sha1_or_path!r}.",
                           "Give the file's full SHA-1 or its path as the entry shows it.")
        entry.files = [f for f in entry.files if not any(f is g for g in gone)]
        kept_keys = {str(f.sha1 or "").lower()[:TEXT_KEY_LEN] for f in entry.files}
        tdir = self.paths.library / entry.slug / "text"
        for key in {str(f.sha1 or "").lower()[:TEXT_KEY_LEN] for f in gone} - kept_keys - {""}:
            if tdir.is_dir():
                for p in list(tdir.iterdir()):
                    if p.name.lower().startswith(key + "."):
                        remove(p)
        try:
            os.rmdir(tdir)                    # only when it is now empty
        except OSError:
            pass
        self._drop_snapshot(entry.slug)       # the parsed copy may hold an abstract cut from the detached file
        return self.update(entry)

    def delete(self, entry_id: str, *, force: bool = False) -> None:
        """Remove an entry for good: its folder (entry.md, extracted text, cards) and its cache lines.

        This is for the privacy purge (an entry built from a file the researcher
        then marked personal). Ordinary housekeeping merges or keeps; nothing
        else in the package deletes an entry. The researcher's own files are not
        touched. Refused while other entries redirect to this one (it survived a
        merge); with `force=True` those redirect tombstones are removed with it.
        """
        entry = self.get_raw(entry_id)
        redirects = [e for e in self.iter_entries(include_merged=True) if e.merged_into == entry.id and e.id != entry.id]
        if redirects and not force:
            raise BSError(f"{len(redirects)} merged entr{'y redirects' if len(redirects) == 1 else 'ies redirect'} "
                          f"to {entry.id} ({', '.join(e.id for e in redirects[:5])}).",
                          "Pass force=True to remove the entry and the redirects that point at it.",
                          code="ENTRY_HAS_REDIRECTS")
        for victim in [*redirects, entry]:
            folder = self.paths.library / victim.slug
            if not remove_tree(folder):
                raise BSError(f"The folder {folder} could not be removed completely.",
                              "Close any program holding a file in it, then run the command again.",
                              code="DELETE_INCOMPLETE")
            self._forget(victim.id, victim.slug)

    def _forget(self, entry_id: str, slug: str) -> None:
        """Take a deleted entry out of the id map, the folder listing and both cache files."""
        self._generation += 1
        self._folder_names().pop(slug.casefold(), None)
        self._next_suffix.clear()             # the folder name is free again
        if self._slug_by_id is not None:
            self._slug_by_id.pop(entry_id, None)
        cached = self._cached_map()
        if entry_id in cached:                # appended lines included: rewrite the file without the id
            cached.pop(entry_id)
            try:
                write_text_atomic(self._map_file, "".join(
                    json.dumps({"id": i, "slug": s}) + "\n" for i, s in cached.items()))
            except (OSError, ValueError):
                pass
        self._drop_snapshot(slug)

    def _drop_snapshot(self, slug: str) -> None:
        """Take one entry's parsed copy (its title and abstract) out of the snapshot cache."""
        snapshot = self._load_snapshot()
        if slug not in snapshot:
            return
        snapshot.pop(slug)
        try:
            write_text_atomic(self._snapshot_file, _SNAPSHOT_HEADER + "\n" + "".join(
                f"{name}\t{mtime}\t{size}\t{line}\n" for name, (mtime, size, line) in snapshot.items()))
        except (OSError, ValueError):
            remove(self._snapshot_file)       # a cache: better gone than holding what was deleted

    def merge(self, keep_id: str, drop_id: str) -> Entry:
        """Fold the entry `drop_id` into `keep_id` and leave a redirect in its place.

        Files, extracted text, notes, projects, ideas and identifiers move to the
        kept entry; fields the kept entry lacks are filled from the dropped one.
        The dropped folder stays as a tombstone whose entry.md says `merged_into`.
        Safe to repeat: merging what is already merged changes nothing, and a
        merge cut short is finished by running it again.
        """
        keep, drop = self.get(keep_id), self.get(drop_id)
        if keep.id == drop.id:
            return keep
        keep_unknown = getattr(keep, "_unknown", None) or {}
        drop_unknown = getattr(drop, "_unknown", None) or {}

        have = {_file_key(f.sha1, f.path): f for f in keep.files}
        for f in drop.files:
            mine = have.get(_file_key(f.sha1, f.path))
            if mine is None:
                keep.files.append(f)
            else:
                mine.read, mine.cited = mine.read or f.read, mine.cited or f.cited
        if drop_unknown:                      # what a newer version wrote on the dropped entry, where the kept one has nothing
            keep._unknown = _merge_unknown(drop_unknown, keep_unknown)

        marker = f"## Merged from {drop.id} "
        if drop.body.strip() and marker not in keep.body:
            keep.body = _append_section(keep.body, f"Merged from {drop.id} ({drop.slug}) on {_today()}", drop.body)

        keep.projects += [p for p in drop.projects if p.casefold() not in {q.casefold() for q in keep.projects}]
        keep.ideas += [i for i in drop.ideas if i not in keep.ideas]

        ids, other = keep.ids, drop.ids
        alts = list(ids.alt_dois or [])
        if not ids.doi:
            ids.doi = other.doi
        elif other.doi and other.doi != ids.doi:
            alts.append(other.doi)
        alts += list(other.alt_dois or [])
        ids.alt_dois = list(dict.fromkeys(d for d in alts if d and d != ids.doi))
        for name in ("arxiv", "acl", "openalex", "dblp"):
            if not getattr(ids, name):
                setattr(ids, name, getattr(other, name))

        for name in ("title", "authors", "venue", "year", "abstract", "oa"):
            if not getattr(keep, name) and getattr(drop, name):
                setattr(keep, name, getattr(drop, name))
                if name == "title":
                    keep.title_source = drop.title_source
                if name in drop.provenance:
                    keep.provenance[name] = drop.provenance[name]
        if _STATUS_RANK.get(drop.status, 0) > _STATUS_RANK.get(keep.status, 0):
            keep.status = drop.status
        keep.touched = max(keep.touched or "", drop.touched or "")
        keep.created = min(filter(None, (keep.created, drop.created)), default="")

        # 1. the kept entry first: from here on nothing the dropped entry knew can be lost
        keep = self.update(keep)
        # 2. then the dropped entry's other files (extracted text, card, bibliography)
        stuck = self._move_contents(self.paths.library / drop.slug, self.paths.library / keep.slug)
        if stuck:
            raise BSError(f"{len(stuck)} file(s) of {drop.slug} could not be moved to {keep.slug}: {stuck[0]}",
                          "Close any program holding the file, then run the merge again.", code="MERGE_INCOMPLETE")
        # 3. last, the tombstone
        tomb = Entry(id=drop.id, slug=drop.slug, schema=drop.schema, kind=drop.kind, kind_confirmed=drop.kind_confirmed,
                     ids=drop.ids, title=drop.title, title_source=drop.title_source, authors=drop.authors,
                     venue=drop.venue, year=drop.year, status=drop.status, resolve_state=drop.resolve_state,
                     merged_into=keep.id, created=drop.created, updated=now_iso(), touched=drop.touched,
                     body=f"Merged into {keep.slug} ({keep.id}) on {_today()}.\n")
        if drop_unknown.get("top"):
            tomb._unknown = {"top": drop_unknown["top"]}
        self._write(self.paths.library / drop.slug / "entry.md", dump_entry(tomb))
        return keep

    def _move_contents(self, src: Path, dst: Path) -> list[str]:
        """Move every file but entry.md from one entry folder to another. Returns what would not move.

        A file the destination already has is left where it is, unless the two
        are identical, in which case the copy in `src` is removed.
        """
        stuck: list[str] = []
        for root, _dirs, files in os.walk(src, topdown=False):
            rel = Path(root).relative_to(src)
            for name in files:
                if (rel == Path(".") and name == "entry.md") or ".tmp" in name:
                    continue
                a, b = Path(root) / name, dst / rel / name
                try:
                    if b.exists():
                        if a.read_bytes() == b.read_bytes():
                            os.unlink(a)
                        continue
                    b.parent.mkdir(parents=True, exist_ok=True)
                    for attempt in range(5):
                        try:
                            os.replace(a, b)
                            break
                        except PermissionError:           # a scanner or editor holding the file for a moment
                            if attempt == 4:
                                raise
                            time.sleep(0.05 * (2 ** attempt))
                except OSError:
                    stuck.append(str(a))
            if rel != Path("."):
                try:
                    os.rmdir(root)                        # only when it is now empty
                except OSError:
                    pass
        return stuck

    # -- the researcher's edits --------------------------------------------------
    def set_status(self, ref: str, status: str) -> Entry:
        status = str(status).strip().lower()
        if status not in READING_STATUSES:
            raise UsageError(f"{status!r} is not a reading status.", f"Use one of: {', '.join(READING_STATUSES)}.")
        entry = self.get(ref)
        entry.status = status
        entry.provenance["status"] = "user"
        return self._touch(entry)

    def set_kind(self, ref: str, kind: str) -> Entry:
        """Set the kind on the researcher's word: it is confirmed from then on."""
        kind = str(kind).strip().lower().replace(" ", "-").replace("_", "-")
        if kind not in KINDS:
            raise UsageError(f"{kind!r} is not a kind of entry.", f"Use one of: {', '.join(KINDS)}.")
        entry = self.get(ref)
        entry.kind, entry.kind_confirmed = kind, True
        entry.provenance["kind"] = "user"
        return self._touch(entry)

    def add_project(self, ref: str, project: str) -> Entry:
        name = self._project_name(project)
        entry = self.get(ref)
        if name.casefold() not in {p.casefold() for p in entry.projects}:
            entry.projects.append(name)
            entry.provenance["projects"] = "user"
        return self._touch(entry)

    def remove_project(self, ref: str, project: str) -> Entry:
        name = self._project_name(project)
        entry = self.get(ref)
        if name.casefold() not in {p.casefold() for p in entry.projects}:
            raise UsageError(f"The entry is not in a project named {name!r}.",
                             "Its projects are: " + (", ".join(entry.projects) or "none") + ".")
        entry.projects = [p for p in entry.projects if p.casefold() != name.casefold()]
        entry.provenance["projects"] = "user"
        return self._touch(entry)

    def add_note(self, ref: str, text: str, *, day: str | None = None) -> Entry:
        """Append a note to the entry's body under a heading with the day's date."""
        text = str(text or "").replace("\r\n", "\n").replace("\x00", "").strip()
        if not text:
            raise UsageError("The note is empty.", "Give the note's text as the value.")
        entry = self.get(ref)
        entry.body = _append_section(entry.body, day or _today(), text)
        return self._touch(entry)

    def set_field(self, ref: str, field: str, value: str) -> Entry:
        """The one door the command uses: status, kind, project (`+name` or `-name`) or note."""
        field = str(field).strip().lower()
        value = "" if value is None else str(value)
        if field == "status":
            return self.set_status(ref, value)
        if field == "kind":
            return self.set_kind(ref, value)
        if field == "note":
            return self.add_note(ref, value)
        if field == "project":
            value = value.strip()
            if value.startswith("-"):
                return self.remove_project(ref, value[1:])
            return self.add_project(ref, value[1:] if value.startswith("+") else value)
        raise UsageError(f"{field!r} cannot be set.", f"Use one of: {', '.join(SETTABLE_FIELDS)}.")

    def _project_name(self, project: str) -> str:
        name = " ".join(str(project or "").split())
        if not name or len(name) > PROJECT_MAX or "|" in name or any(ord(c) < 32 for c in name):
            raise UsageError(f"{name!r} is not a usable project name.",
                             f"Use 1 to {PROJECT_MAX} characters, without `|`: `+name` adds, `-name` removes.")
        return name

    def _touch(self, entry: Entry) -> Entry:
        entry.touched = now_iso()
        return self.update(entry)

    # -- extracted text --------------------------------------------------------
    def write_text(self, entry_id: str, key: str, parser: str, markdown: str) -> Path:
        path = self.entry_dir(entry_id) / "text" / f"{key[:TEXT_KEY_LEN]}.{parser}.md"
        self._write(path, markdown)
        return path

    def text_for(self, entry_id: str, parser: str) -> TextRef | None:
        """The extracted text one parser produced (newest file first), or None."""
        entry = self.get(entry_id)
        tdir = self.paths.library / entry.slug / "text"
        if not tdir.is_dir():
            return None
        order = [f.sha1[:TEXT_KEY_LEN] for f in reversed(entry.files)]
        found = sorted((p for p in tdir.glob(f"*.{parser}.md")),
                       key=lambda p: (order.index(p.name.split(".")[0]) if p.name.split(".")[0] in order else len(order), p.name))
        if not found:
            return None
        p = found[0]
        return TextRef(path=str(p), key=p.name.split(".")[0], parser=parser, markdown=read_text(p))

    def best_text(self, entry_id: str) -> TextRef | None:
        """The best extracted text of the entry: by parser preference, newest file first."""
        entry = self.get(entry_id)
        tdir = self.paths.library / entry.slug / "text"
        if not tdir.is_dir():
            return None
        order = [f.sha1[:TEXT_KEY_LEN] for f in reversed(entry.files)]
        cands = []
        for p in tdir.glob("*.md"):
            key, _, rest = p.name.partition(".")
            parser = rest[:-3]
            if parser in PARSER_PREFERENCE:
                cands.append((PARSER_PREFERENCE.index(parser), order.index(key) if key in order else len(order), p, key, parser))
        if not cands:
            return None
        _, _, p, key, parser = sorted(cands, key=lambda c: (c[0], c[1], c[2].name))[0]
        return TextRef(path=str(p), key=key, parser=parser, markdown=read_text(p))
