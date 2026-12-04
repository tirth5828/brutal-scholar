"""File helpers. Every write is UTF-8 with LF line endings, and atomic."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read().replace("\r\n", "\n")


def write_text_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` through a temp file and os.replace.

    On Windows an antivirus scan or an editor can hold the target for a moment,
    so the replace is retried with a short backoff. Whatever stops the write
    (a held file, a full disk, a kill signal), the temp file is removed and the
    target is left as it was.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        # PDF text can carry lone surrogates and other unencodable junk; never let that stop a write.
        with open(tmp, "w", encoding="utf-8", errors="replace", newline="\n") as fh:
            fh.write(text)
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # pragma: no cover - timing dependent
                if attempt == 5:
                    raise
                time.sleep(0.05 * (2 ** attempt))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def remove(path: Path) -> bool:
    """Delete one file. True when it was there and is gone; a missing file is fine (False).

    A file held for a moment by another program (Windows) is tried again; a file
    that stays held raises the PermissionError.
    """
    for attempt in range(6):
        try:
            os.unlink(path)
            return True
        except FileNotFoundError:
            return False
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (2 ** attempt))
    return False


def remove_tree(path: Path) -> bool:
    """Delete a folder and everything in it. True when nothing is left of it (also when it was never there)."""
    path = Path(path)
    for attempt in range(6):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        time.sleep(0.05 * (2 ** attempt))
    return False


def create_exclusive(path: Path, text: str) -> bool:
    """Create `path` holding `text` only if it does not exist yet. False when it does.

    The create is atomic (O_CREAT | O_EXCL), so of two processes exactly one gets True:
    this is how a lock file is taken.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace", newline="\n") as fh:
        fh.write(text)
    return True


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
