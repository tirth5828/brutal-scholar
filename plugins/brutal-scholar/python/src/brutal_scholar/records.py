"""Plain-file records: Markdown with YAML front matter. CONTRACT FILE: owned by the lead.

Projects, experiments, ideas, teams and people are each one Markdown file whose
front matter holds the fields and whose body holds free notes. They are the
truth (ADR 0002); anything built from them can be deleted and rebuilt.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import yaml

from .errors import BSError
from .fsutil import read_text, write_text_atomic

_FENCE = re.compile(r"^---[ \t]*$", re.M)
_RESERVED = {"con", "prn", "aux", "nul", "conin$", "conout$",
             *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


class BadRecord(BSError):
    code = "BAD_RECORD"


def split_front_matter(text: str) -> tuple[dict, str]:
    """(meta, body) from a Markdown text. A text with no front matter is all body."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    if not text.startswith("---"):
        return {}, text
    fences = list(_FENCE.finditer(text))
    if len(fences) < 2 or fences[0].start() != 0:
        return {}, text
    front = text[fences[0].end():fences[1].start()]
    body = text[fences[1].end():].lstrip("\n")
    try:
        meta = yaml.safe_load(front) or {}
    except yaml.YAMLError as exc:
        raise BadRecord(f"The front matter does not parse: {exc}", "Fix the YAML between the two --- lines.")
    if not isinstance(meta, dict):
        raise BadRecord("The front matter is not a mapping.", "Fix the YAML between the two --- lines.")
    return meta, body


def dump_record(meta: dict, body: str = "") -> str:
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)
    body = (body or "").replace("\r\n", "\n")
    return f"---\n{front}---\n" + (f"\n{body.rstrip()}\n" if body.strip() else "")


def read_record(path: Path) -> tuple[dict, str]:
    """(meta, body) of one record. Raises BadRecord with the file named when it cannot be read."""
    path = Path(path)
    try:
        return split_front_matter(read_text(path))
    except BadRecord as exc:
        raise BadRecord(f"{path.name}: {exc.message}", exc.fix)


def write_record(path: Path, meta: dict, body: str = "") -> None:
    """Write one record atomically, UTF-8 with LF."""
    write_text_atomic(Path(path), dump_record(meta, body))


def next_id(folder: Path, prefix: str, width: int = 4) -> str:
    """The next free id such as `idea-0008`, from the names (files or folders) already in `folder`."""
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)(?:\.md)?$")
    highest = 0
    folder = Path(folder)
    if folder.is_dir():
        for child in folder.iterdir():
            m = pattern.match(child.name)
            if m:
                highest = max(highest, int(m.group(1)))
    return f"{prefix}-{highest + 1:0{width}d}"


def slug(text: str, limit: int = 40) -> str:
    """A readable, ASCII, Windows-safe name: lower case words joined by dashes, at most `limit` characters."""
    ascii_text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())
    out = ""
    for word in words:
        nxt = f"{out}-{word}" if out else word
        if len(nxt) > limit:
            out = out or word[:limit]
            break
        out = nxt
    out = out or "untitled"
    if out in _RESERVED:
        out += "-x"
    return out
