"""The folder watcher: one pass is what a scheduled task runs. WORKSTREAM K2 owns this file.

A pass does two things, then records itself in `state/watcher.json`:

1. moves new seeds from the drop folder (`config.drop_folder`, where the phone's capture lands)
   into the idea inbox, through the idea path's own `ideas.pending` and `ideas.capture`: the seed's
   bytes are kept exactly, with its capture time and channel in the inbox file's front matter;
2. ingests new or changed PDFs in the paper folders (`config.paper_folders`) with the ordinary
   incremental ingest (`ingest.ingest`): settled files are skipped without being opened.

Promises:

* A pass never overlaps another pass (a lock file in state/), and it respects the ingest lock:
  when another ingest holds it, the pass says "busy" and exits 0; the seeds are still moved.
* `--dry-run` changes nothing: no file is moved, read into the library or written, the state included.
* An empty data folder, no configured folders, a folder on a drive that is not connected: an
  empty pass with a warning, never a traceback.
* A network drop folder (\\\\host\\share) is never opened: on Windows even a look at one can send
  the user's credentials to that host.
* Nothing here creates a scheduled task. The library-watch skill sets one up only after a yes.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import ideas as ideas_mod
from . import ingest as ing
from . import rules as rules_mod
from . import scan as scan_mod
from .config import Config
from .errors import BSError
from .fsutil import read_json, remove, write_json_atomic
from .journal import Journal, RunLock, abs_path, norm_path, read_jsonl_tolerant
from .model import shown_path
from .paths import DataPaths

STATE_SCHEMA = 1
LISTED_MAX = 50                         # paths listed one by one in a dry run; the counts cover all
_NETWORK = re.compile(r"^\s*[\\/]{2}")
COUNTS = ("pdf", "new", "attached", "known", "unchanged", "opened", "personal", "not_paper", "unsure",
          "unreadable", "skipped_by_rule", "did_not_finish", "superseded", "failed", "possible_duplicates", "merged",
          "quarantine", "complete")

Say = Callable[[str], None]


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _shown(path) -> str:
    return shown_path(str(path).replace("\\", "/"))


def lock_file(paths: DataPaths) -> Path:
    """One pass at a time: a scheduled pass that starts while the last one still runs leaves at once."""
    return paths.state / "watcher.lock"


def command_path() -> str | None:
    """The full path of the `brutal-scholar` command, for a scheduled task or a client's config."""
    found = shutil.which("brutal-scholar")
    if found:
        return found.replace("\\", "/")
    beside = shutil.which("brutal-scholar", path=os.path.dirname(sys.executable))   # the venv's own scripts
    return beside.replace("\\", "/") if beside else None


# --------------------------------------------------------------------------- what is watched


def _folders(cfg: Config) -> list[dict]:
    out = []
    for raw in cfg.paper_folders or []:
        p = abs_path(raw)
        network = bool(_NETWORK.match(str(raw)))
        out.append({"path": _shown(p), "present": (not network) and Path(p).is_dir(), "_path": p,
                    **({"network": True} if network else {})})
    return out


def _drop(paths: DataPaths, cfg: Config) -> dict | None:
    raw = str(getattr(cfg, "drop_folder", "") or "").strip()
    if not raw:
        return None
    if _NETWORK.match(raw):
        return {"path": _shown(raw), "present": False, "network": True}
    folder = ideas_mod.drop_folder(paths, cfg)
    return {"path": _shown(folder), "present": folder.is_dir(), "network": False, "_path": folder}


def _public(d: dict | None) -> dict | None:
    return None if d is None else {k: v for k, v in d.items() if not k.startswith("_")}


# --------------------------------------------------------------------------- the drop folder


def _seeds(paths: DataPaths, cfg: Config, drop: dict | None, *, dry_run: bool, warn: Say) -> dict:
    out = {"moved": [], "left": []}
    if dry_run:
        out = {"would_move": [], "left": []}
    if drop is None:
        return out
    if drop["network"]:
        warn(f"The drop folder {drop['path']} is a network path. The watcher never opens one; point "
             "drop_folder at a folder on this computer that the phone's sync app fills.")
        return out
    if not drop["present"]:
        warn(f"The drop folder {drop['path']} is not there. Check that the phone's sync app is running, or "
             "point at it again with `brutal-scholar config set drop_folder <folder>`.")
        return out
    for seed in ideas_mod.pending(paths, cfg, warn):
        if seed.source != "drop":
            continue
        name = seed.path.name
        if not seed.seed.strip():
            out["left"].append({"file": name, "reason": "it is empty"})
            continue
        try:
            text = seed.seed.decode("utf-8")
        except UnicodeDecodeError:
            out["left"].append({"file": name, "reason": "it is not UTF-8 text"})
            continue
        if not text.strip():                     # only Unicode spaces: nothing the inbox could take
            out["left"].append({"file": name, "reason": "it is empty"})
            continue
        if dry_run:
            out["would_move"].append(name)
            continue
        try:
            made = ideas_mod.capture(paths, text, seed.via, seed.captured)
        except BSError as exc:                   # one seed that cannot be written must not stop the pass
            out["left"].append({"file": name, "reason": f"it could not be moved: {exc.message}"})
            continue
        try:
            remove(seed.path)
        except OSError:                          # held by the sync app: undo, so the next pass does not take it twice
            try:
                remove(paths.inbox / made["file"])
            except OSError:
                pass
            out["left"].append({"file": name, "reason": "it is in use; the next pass tries again"})
            continue
        out["moved"].append(name)
    return out


# --------------------------------------------------------------------------- the paper folders


def _plan(paths: DataPaths, roots: list[Path]) -> dict:
    """What a pass would open, from names, sizes and times only, against the journal. Writes nothing."""
    rules = rules_mod.load_rules(paths)
    journal = Journal(paths.scan_journal, readonly=True)
    skipped = {norm_path(r["path"]) for r in read_jsonl_tolerant(paths.skip_list)[0] if r.get("path")}
    new, changed, unchanged, personal = [], [], 0, 0
    for cand in scan_mod.iter_candidates(roots, rules):
        if cand.name_verdict == "personal" or norm_path(cand.path) in skipped:
            personal += 1
            continue
        rec = journal.get(cand.path)
        if rec is None:
            new.append(cand.path)
        elif not Journal.same_file(rec, cand.size, cand.mtime_ns):
            changed.append(cand.path)
        else:
            unchanged += 1
    return {"status": "dry-run", "new": [_shown(p) for p in new[:LISTED_MAX]],
            "changed": [_shown(p) for p in changed[:LISTED_MAX]], "new_count": len(new),
            "changed_count": len(changed), "unchanged": unchanged, "personal": personal}


def _ingest(paths: DataPaths, cfg: Config, roots: list[Path], say: Say, warn: Say) -> dict:
    try:
        report = ing.ingest(paths, roots, offline=cfg.offline, config=cfg, progress=say, sync_index=True)
    except BSError as exc:
        if exc.code != "BUSY":
            raise
        return {"status": "busy", "detail": "another ingest is working on this data folder; the next pass goes on"}
    for note in report.pop("notes", []) or []:
        warn(note)
    out = {"status": "done", **{k: report.get(k) for k in COUNTS if k in report}}
    index = report.get("index") or {}
    if index.get("skipped"):
        out["index"] = f"skipped: {index['skipped']}"
    return out


# --------------------------------------------------------------------------- the pass


def read_state(paths: DataPaths) -> dict:
    """The recorded state, or a fresh one when there is none or it cannot be read."""
    try:
        state = read_json(paths.watcher_state, default=None)
    except (ValueError, OSError):
        state = None
    if not isinstance(state, dict):
        state = {}
    state.setdefault("schema", STATE_SCHEMA)
    if not isinstance(state.get("passes"), int):
        state["passes"] = 0
    if not isinstance(state.get("last_pass"), dict):
        state["last_pass"] = None
    return state


def run_pass(paths: DataPaths, cfg: Config, *, dry_run: bool = False, say: Say | None = None,
             warn: Say | None = None) -> dict:
    """One pass. See the module docstring."""
    say = say or (lambda _m: None)
    warnings: list[str] = []

    def note(message: str) -> None:
        if message not in warnings:
            warnings.append(message)
        if warn is not None:
            warn(message)

    folders, drop = _folders(cfg), _drop(paths, cfg)
    for f in folders:
        if f.get("network"):
            note(f"The paper folder {f['path']} is a network path; the watcher never opens one.")
        elif not f["present"]:
            note(f"The paper folder {f['path']} is not there; it was left out of this pass.")
    roots = [Path(f["_path"]) for f in folders if f["present"]]
    started, t0 = _now(), time.monotonic()
    nothing = not folders and drop is None
    base = {"dry_run": bool(dry_run), "folders": [_public(f) for f in folders], "drop_folder": _public(drop)}

    if dry_run:
        plan = _plan(paths, roots) if roots else {"status": "skipped", "detail": "no paper folder to look at"}
        return {**base, "outcome": "nothing-to-watch" if nothing else "dry-run", "ingest": plan,
                "seeds": _seeds(paths, cfg, drop, dry_run=True, warn=note), "warnings": warnings}

    lock = RunLock(lock_file(paths))
    try:
        lock.acquire()
    except BSError as exc:
        if exc.code != "BUSY":
            raise
        return {**base, "outcome": "busy", "reason": "another watcher pass is running; this one did nothing",
                "ingest": {"status": "skipped"}, "seeds": {"moved": [], "left": []}, "warnings": warnings}
    try:
        seeds = _seeds(paths, cfg, drop, dry_run=False, warn=note)
        error = None
        if roots:
            try:
                ingested = _ingest(paths, cfg, roots, say, note)
            except BSError as exc:
                error = exc
                ingested = {"status": "error", "code": exc.code, "message": exc.message, "fix": exc.fix}
        else:
            ingested = {"status": "skipped", "detail": "no paper folder to look at"}
        outcome = ("error" if error else "busy" if ingested["status"] == "busy"
                   else "nothing-to-watch" if nothing else "ok")
        record = {**base, "outcome": outcome, "started": started, "finished": _now(),
                  "seconds": round(time.monotonic() - t0, 2), "ingest": ingested, "seeds": seeds,
                  "warnings": warnings}
        record.pop("dry_run")
        state = read_state(paths)
        state["passes"] += 1
        state["last_pass"] = record
        write_json_atomic(paths.watcher_state, state)
    finally:
        lock.release()
    if error is not None:
        raise error
    return {"dry_run": False, **record, "state_file": _shown(paths.watcher_state)}


def status(paths: DataPaths, cfg: Config) -> dict:
    """The folders watched now, and the last pass with what it found. Opens no PDF and changes nothing."""
    state = read_state(paths)
    return {"folders": [_public(f) for f in _folders(cfg)], "drop_folder": _public(_drop(paths, cfg)),
            "passes": state["passes"], "last_pass": state["last_pass"], "command": command_path(),
            "state_file": _shown(paths.watcher_state)}
