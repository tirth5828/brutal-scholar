"""The entry store: plain files are the source of truth (ADR 0002). WORKSTREAM A owns this file.

library/<slug>/entry.md        YAML front matter (model.Entry) + the researcher's notes as the body
library/<slug>/text/<key>.<parser>.md
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from pathlib import Path
from typing import Iterator

import yaml

from .contracts import PARSER_PREFERENCE, TEXT_KEY_LEN
from .errors import NotFound, NotImplementedYet
from .fsutil import read_text, write_text_atomic
from .model import Entry, FileRef, TextRef, now_iso
from .paths import DataPaths

_FM = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
SLUG_MAX = 48


def new_entry_id() -> str:
    return "e-" + uuid.uuid4().hex[:10]


def slugify(entry: Entry) -> str:
    """A readable, ASCII, Windows-safe folder name such as 2017-vaswani-attention-is-all."""
    def ascii_words(s: str) -> list[str]:
        s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
        return [w for w in re.split(r"[^a-z0-9]+", s) if w]
    parts: list[str] = []
    if entry.year:
        parts.append(str(entry.year))
    if entry.authors:
        fam = ascii_words(entry.authors[0].name)
        if fam:
            parts.append(fam[-1])
    parts += ascii_words(entry.title)[:5]
    slug = "-".join(parts)[:SLUG_MAX].strip("-") or "untitled"
    if slug in _RESERVED:
        slug += "-entry"
    return slug


def dump_entry(entry: Entry) -> str:
    fm = yaml.safe_dump(entry.to_front_matter(), sort_keys=False, allow_unicode=True, width=1000)
    body = entry.body or ""
    return "---\n" + fm + "---\n" + (("\n" + body) if body and not body.startswith("\n") else body)


def load_entry(text: str) -> Entry:
    m = _FM.match(text.replace("\r\n", "\n"))
    if not m:
        raise ValueError("entry.md has no front matter")
    meta = yaml.safe_load(m.group(1)) or {}
    body = m.group(2)
    return Entry.from_front_matter(meta, body[1:] if body.startswith("\n") else body)


class Store:
    def __init__(self, paths: DataPaths):
        self.paths = paths
        self._slug_by_id: dict[str, str] | None = None

    # -- lookup ----------------------------------------------------------------
    def _map(self) -> dict[str, str]:
        if self._slug_by_id is None:
            self._slug_by_id = {}
            if self.paths.library.exists():
                for d in sorted(self.paths.library.iterdir()):
                    f = d / "entry.md"
                    if f.is_file():
                        try:
                            self._slug_by_id[load_entry(read_text(f)).id] = d.name
                        except Exception:
                            continue
        return self._slug_by_id

    def _dir(self, ref: str) -> Path:
        m = self._map()
        slug = m.get(ref) or (ref if (self.paths.library / ref / "entry.md").is_file() else None)
        if not slug:
            raise NotFound(f"No entry {ref!r} in the library.", "List entries with `brutal-scholar entry list`.")
        return self.paths.library / slug

    def get(self, ref: str) -> Entry:
        """By entry id or by slug."""
        return load_entry(read_text(self._dir(ref) / "entry.md"))

    def iter_entries(self) -> Iterator[Entry]:
        if not self.paths.library.exists():
            return
        for d in sorted(self.paths.library.iterdir()):
            f = d / "entry.md"
            if f.is_file():
                try:
                    yield load_entry(read_text(f))
                except Exception:
                    continue

    # -- writes (plain files first, always) ------------------------------------
    def create(self, entry: Entry) -> Entry:
        entry.id = entry.id or new_entry_id()
        now = now_iso()
        entry.created = entry.created or now
        entry.updated = now
        base = slugify(entry)
        slug, n = base, 2
        existing = {p.name.casefold() for p in self.paths.library.iterdir()} if self.paths.library.exists() else set()
        while slug.casefold() in existing:
            slug, n = f"{base[:SLUG_MAX - 4]}-{n}", n + 1
        entry.slug = slug
        write_text_atomic(self.paths.library / slug / "entry.md", dump_entry(entry))
        self._map()[entry.id] = slug
        return entry

    def update(self, entry: Entry) -> Entry:
        d = self._dir(entry.id)
        entry.slug = d.name
        entry.updated = now_iso()
        write_text_atomic(d / "entry.md", dump_entry(entry))
        return entry

    def attach_file(self, entry_id: str, file: FileRef) -> Entry:
        entry = self.get(entry_id)
        for i, f in enumerate(entry.files):
            if f.sha1 == file.sha1 and f.path.casefold() == file.path.casefold():
                entry.files[i] = file
                break
        else:
            entry.files.append(file)
        return self.update(entry)

    def merge(self, keep_id: str, drop_id: str) -> Entry:
        raise NotImplementedYet("Merging two entries is not built yet.", "Workstream A.")

    # -- extracted text --------------------------------------------------------
    def write_text(self, entry_id: str, key: str, parser: str, markdown: str) -> Path:
        path = self._dir(entry_id) / "text" / f"{key[:TEXT_KEY_LEN]}.{parser}.md"
        write_text_atomic(path, markdown)
        return path

    def text_for(self, entry_id: str, parser: str) -> TextRef | None:
        """The extracted text one parser produced (newest file first), or None."""
        tdir = self._dir(entry_id) / "text"
        if not tdir.is_dir():
            return None
        entry = self.get(entry_id)
        order = [f.sha1[:TEXT_KEY_LEN] for f in reversed(entry.files)]
        found = sorted((p for p in tdir.glob(f"*.{parser}.md")),
                       key=lambda p: (order.index(p.name.split(".")[0]) if p.name.split(".")[0] in order else len(order), p.name))
        if not found:
            return None
        p = found[0]
        return TextRef(path=str(p), key=p.name.split(".")[0], parser=parser, markdown=read_text(p))

    def best_text(self, entry_id: str) -> TextRef | None:
        """The best extracted text of the entry: by parser preference, newest file first."""
        tdir = self._dir(entry_id) / "text"
        if not tdir.is_dir():
            return None
        entry = self.get(entry_id)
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
