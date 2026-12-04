"""The scan journal, the run lock and the two path lists. WORKSTREAM G owns this file.

The journal (`state/scan-journal.jsonl`) is what makes ingest safe to kill and
rerun. It is append-only: one self-contained JSON line per event, and the last
line of a path is that path's state.

    {"ev": "begin"}                                   a run started
    {"ev": "start",  path, size, mtime_ns, n}         written BEFORE the file is opened
    {"ev": "probed", path, size, mtime_ns, verdict}   the parser came back
    {"ev": "done",   path, size, mtime_ns, verdict, entry, sha1}   the outcome is on disk
    {"ev": "stop",   path, size, mtime_ns, n}         the researcher stopped the run during this file
    {"ev": "forget", path}                            drop what is known about this path
    {"ev": "end", complete}                           the run finished

What the next run does with a path whose size and mtime are unchanged:

    start            the parser crashed or hung on it: quarantine, never reopened automatically
    stop, n >= 2     stopped twice in a row during this same file: treated as a hang
    stop, n == 1     the run was stopped by hand: opened again
    probed           the parser is fine, the run died before the outcome was stored: opened again
    done             skipped without opening

A path whose size or mtime changed is always opened again.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .errors import BSError
from .fsutil import append_jsonl, read_text, write_text_atomic
from .model import now_iso

RUN_EVENTS = ("begin", "end")
STOPS_BEFORE_QUARANTINE = 2      # a second stop in a row during the same file is treated as a hang
COMPACT_SLACK = 64               # lines beyond two per path before the journal is rewritten


def norm_path(path: str) -> str:
    """The key a path is compared by: forward slashes, case-folded (Windows names ignore case)."""
    return str(path).replace("\\", "/").rstrip("/").casefold()


def abs_path(path: str | os.PathLike) -> str:
    """An absolute path with forward slashes. Nothing is resolved, so the name stays the researcher's own."""
    return os.path.abspath(os.path.expanduser(str(path))).replace("\\", "/")


def read_jsonl_tolerant(path: Path) -> tuple[list[dict], bool]:
    """(records, clean). A run killed in the middle of a write leaves a torn last line: it is dropped."""
    try:
        text = read_text(path)
    except FileNotFoundError:
        return [], True
    clean = text == "" or text.endswith("\n")
    out: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            clean = False
            continue
        if isinstance(rec, dict):
            out.append(rec)
        else:
            clean = False
    return out, clean


def _dump(records) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)


class Journal:
    def __init__(self, path: Path, *, readonly: bool = False):
        self.path = Path(path)
        self.readonly = readonly
        self.state: dict[str, dict] = {}      # norm path -> the last line of that path
        self.last_run: dict | None = None     # the last begin or end line
        self._lines = 0
        self._load()

    # -- reading -----------------------------------------------------------------
    def _load(self) -> None:
        records, clean = read_jsonl_tolerant(self.path)
        self._lines = len(records)
        for rec in records:
            self._apply(rec)
        if not clean and not self.readonly:
            self.compact(force=True)          # so the next append does not join a torn line

    def _apply(self, rec: dict) -> None:
        ev = rec.get("ev")
        if ev in RUN_EVENTS:
            self.last_run = rec
            return
        path = rec.get("path")
        if not path:
            return
        if ev == "forget":
            self.state.pop(norm_path(path), None)
        else:
            self.state[norm_path(path)] = rec

    def get(self, path: str) -> dict | None:
        return self.state.get(norm_path(path))

    @staticmethod
    def unfinished(rec: dict | None) -> bool:
        """The parser did not come back from this file (a crash, a hang, or a second stop in a row)."""
        if not rec:
            return False
        return rec.get("ev") == "start" or (rec.get("ev") == "stop" and int(rec.get("n") or 0) >= STOPS_BEFORE_QUARANTINE)

    @staticmethod
    def same_file(rec: dict | None, size: int, mtime_ns: int) -> bool:
        return bool(rec) and rec.get("size") == size and rec.get("mtime_ns") == mtime_ns

    def summary(self) -> dict:
        by: dict[str, int] = {}
        unfinished = 0
        for rec in self.state.values():
            if rec.get("ev") == "done":
                by[rec.get("verdict") or "?"] = by.get(rec.get("verdict") or "?", 0) + 1
            elif self.unfinished(rec):
                unfinished += 1
        last = self.last_run or {}
        return {"files": len(self.state), "by_verdict": dict(sorted(by.items())), "unfinished": unfinished,
                "last_run": {"state": {"begin": "interrupted", "end": "finished"}.get(last.get("ev"), "never"),
                             "complete": bool(last.get("complete")) if last.get("ev") == "end" else False,
                             "at": last.get("at")}}

    # -- writing -----------------------------------------------------------------
    def _write(self, rec: dict) -> None:
        rec["at"] = now_iso()
        append_jsonl(self.path, rec)
        self._lines += 1
        self._apply(rec)

    def begin_run(self) -> bool:
        """Mark the start of a run. True when the run before this one did not finish its work."""
        last = self.last_run
        resumed = bool(last) and (last.get("ev") == "begin" or not last.get("complete", True))
        self._write({"ev": "begin"})
        return resumed

    def end_run(self, *, complete: bool) -> None:
        self._write({"ev": "end", "complete": bool(complete)})
        self.compact()

    def start(self, path: str, size: int, mtime_ns: int) -> None:
        prev = self.get(path)
        stops = int(prev.get("n") or 0) if prev and prev.get("ev") == "stop" and self.same_file(prev, size, mtime_ns) else 0
        self._write({"ev": "start", "path": path, "size": size, "mtime_ns": mtime_ns, "n": stops})

    def probed(self, path: str, size: int, mtime_ns: int, verdict: str) -> None:
        self._write({"ev": "probed", "path": path, "size": size, "mtime_ns": mtime_ns, "verdict": verdict})

    def done(self, path: str, size: int, mtime_ns: int, verdict: str, *, entry: str | None = None,
             sha1: str | None = None) -> None:
        self._write({"ev": "done", "path": path, "size": size, "mtime_ns": mtime_ns, "verdict": verdict,
                     "entry": entry, "sha1": sha1 or None})

    def stop(self, path: str, size: int, mtime_ns: int) -> None:
        prev = self.get(path)
        self._write({"ev": "stop", "path": path, "size": size, "mtime_ns": mtime_ns,
                     "n": int((prev or {}).get("n") or 0) + 1})

    def forget(self, path: str) -> None:
        if self.get(path) is not None:
            self._write({"ev": "forget", "path": path})

    def compact(self, *, force: bool = False) -> bool:
        """Rewrite the journal as one line per path. Lines about personal files are dropped:
        the skip list already says not to open them, and the journal keeps no other trace."""
        keep = [r for r in self.state.values() if not (r.get("ev") == "done" and r.get("verdict") == "personal")]
        keep = [r for r in keep if r.get("ev") != "probed"]          # a probed file is opened again anyway
        dropped = len(self.state) - len(keep)
        if not (force or dropped or self._lines > 2 * len(keep) + COMPACT_SLACK):
            return False
        records = keep + ([self.last_run] if self.last_run else [])
        write_text_atomic(self.path, _dump(records))
        self.state = {norm_path(r["path"]): r for r in keep}
        self._lines = len(records)
        return True


class PathList:
    """A JSONL file with one line per path: the quarantine and the skip list."""

    def __init__(self, file: Path):
        self.file = Path(file)
        records, clean = read_jsonl_tolerant(self.file)
        self.items: dict[str, dict] = {}
        for rec in records:
            if rec.get("path"):
                self.items[norm_path(rec["path"])] = rec
        if not clean or len(self.items) != len(records):
            self._rewrite()

    def __contains__(self, path: str) -> bool:
        return norm_path(path) in self.items

    def __len__(self) -> int:
        return len(self.items)

    def get(self, path: str) -> dict | None:
        return self.items.get(norm_path(path))

    def values(self) -> list[dict]:
        return list(self.items.values())

    def _rewrite(self) -> None:
        if self.items or self.file.exists():
            write_text_atomic(self.file, _dump(self.items.values()))

    def add(self, item: dict, *, replace: bool = False) -> bool:
        """Add one line for the item's path. An existing line stays unless `replace` is set."""
        key = norm_path(item["path"])
        if key in self.items:
            if not replace or self.items[key] == item:
                return False
            self.items[key] = item
            self._rewrite()
            return True
        self.items[key] = item
        append_jsonl(self.file, item)
        return True

    def remove(self, path: str) -> dict | None:
        item = self.items.pop(norm_path(path), None)
        if item is not None:
            self._rewrite()
        return item


# -- one ingest at a time ----------------------------------------------------------
def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes                       # os.kill(pid, 0) would TERMINATE the process on Windows
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        k32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
        k32.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = k32.OpenProcess(0x1000, 0, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5             # access denied: it exists, it is not ours
        try:
            code = ctypes.c_uint32()
            return bool(k32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class RunLock:
    """Two ingests writing the same library at once could each create the same entry.

    The lock is a file holding the owner's process ID. A lock whose owner is no
    longer running (a killed run) is taken over at once, so a rerun never waits.
    """
    UNREADABLE_STALE_SECONDS = 60

    def __init__(self, file: Path):
        self.file = Path(file)
        self.held = False

    def _stale(self) -> bool:
        try:
            holder = json.loads(read_text(self.file))
            pid = int(holder.get("pid") or 0)
        except FileNotFoundError:
            return True
        except (ValueError, AttributeError, TypeError):
            try:                                              # half-written: stale once it is old enough
                return time.time() - self.file.stat().st_mtime > self.UNREADABLE_STALE_SECONDS
            except OSError:
                return True
        return pid == os.getpid() or not _pid_alive(pid)

    def acquire(self) -> "RunLock":
        self.file.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            try:
                # An exclusive create is the lock itself, so it cannot go through fsutil's replace.
                fd = os.open(str(self.file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._stale():
                    try:
                        os.unlink(self.file)
                    except OSError:
                        pass
                    continue
                break
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps({"pid": os.getpid(), "at": now_iso()}) + "\n")
            self.held = True
            return self
        raise BSError("Another ingest is already working on this data folder.",
                      "Wait for it to finish, then run the command again.", code="BUSY")

    def release(self) -> None:
        if self.held:
            self.held = False
            try:
                os.unlink(self.file)
            except OSError:
                pass

    def busy(self) -> bool:
        return self.file.exists() and not self._stale()

    def __enter__(self) -> "RunLock":
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()
