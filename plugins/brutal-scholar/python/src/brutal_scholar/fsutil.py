"""File helpers. Every write is UTF-8 with LF line endings, and atomic."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read().replace("\r\n", "\n")


def write_text_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` through a temp file and os.replace.

    On Windows an antivirus scan or an editor can hold the target for a moment,
    so the replace is retried with a short backoff.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    # PDF text can carry lone surrogates and other unencodable junk; never let that stop a write.
    with open(tmp, "w", encoding="utf-8", errors="replace", newline="\n") as fh:
        fh.write(text)
    last = None
    for attempt in range(6):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as exc:  # pragma: no cover - timing dependent
            last = exc
            time.sleep(0.05 * (2 ** attempt))
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise last  # type: ignore[misc]


def read_json(path: Path, default=None):
    try:
        return json.loads(read_text(path))
    except FileNotFoundError:
        return default


def write_json_atomic(path: Path, obj) -> None:
    write_text_atomic(path, json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n")


def append_jsonl(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", errors="replace", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list:
    try:
        return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]
    except FileNotFoundError:
        return []
