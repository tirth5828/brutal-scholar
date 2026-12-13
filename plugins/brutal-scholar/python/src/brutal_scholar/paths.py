"""Where things live. CONTRACT FILE: owned by the lead; do not edit in a workstream.

Two places exist outside any code repo:

* the app home (`~/.brutal-scholar/`): the pointer to the data folder, the
  installed version, and model caches. Harness-neutral, so every edition finds it.
* the data folder (default `~/brutal-scholar-data`): the researcher's record, as
  plain files. Indexes and caches inside it are rebuildable (ADR 0002).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .errors import NotSetUp
from .fsutil import read_json, write_json_atomic

DEFAULT_DATA_DIRNAME = "brutal-scholar-data"


def app_home() -> Path:
    """`~/.brutal-scholar`, or BRUTAL_SCHOLAR_HOME (a non-secret override used by tests)."""
    override = os.environ.get("BRUTAL_SCHOLAR_HOME")
    return Path(override) if override else Path.home() / ".brutal-scholar"


def pointer_file() -> Path:
    return app_home() / "config.json"


def installed_version_file() -> Path:
    return app_home() / "installed-version"


def models_dir() -> Path:
    return app_home() / "models"


def default_data_dir() -> Path:
    return Path.home() / DEFAULT_DATA_DIRNAME


@dataclass(frozen=True)
class DataPaths:
    root: Path

    # -- the researcher's record (plain files) ---------------------------------
    @property
    def config(self) -> Path: return self.root / "config.json"
    @property
    def setup_notes(self) -> Path: return self.root / "SETUP-NOTES.md"
    @property
    def library(self) -> Path: return self.root / "library"          # one folder per entry
    @property
    def papers(self) -> Path: return self.root / "papers"            # PDFs the system fetched itself
    @property
    def projects(self) -> Path: return self.root / "projects"
    @property
    def ideas(self) -> Path: return self.root / "ideas"              # never mirrored (ADR 0003)
    @property
    def inbox(self) -> Path: return self.root / "inbox"              # captured seeds
    @property
    def briefs(self) -> Path: return self.root / "briefs"
    @property
    def reviews(self) -> Path: return self.root / "reviews"
    @property
    def venues(self) -> Path: return self.root / "venues"            # venue briefs and the watch list
    @property
    def experiments(self) -> Path: return self.root / "experiments"
    @property
    def collab(self) -> Path: return self.root / "collab"            # teams, meeting docs, digests
    @property
    def personas(self) -> Path: return self.root / "personas"        # custom personas
    @property
    def board(self) -> Path: return self.root / "board"
    @property
    def inbox_done(self) -> Path: return self.inbox / "done"         # seeds already taken in
    @property
    def watch_list(self) -> Path: return self.venues / "watch.json"
    @property
    def watch_history(self) -> Path: return self.venues / "watch-history.jsonl"
    @property
    def teams(self) -> Path: return self.collab / "teams"
    @property
    def people(self) -> Path: return self.collab / "people"

    # -- state and logs --------------------------------------------------------
    @property
    def state(self) -> Path: return self.root / "state"
    @property
    def scan_journal(self) -> Path: return self.state / "scan-journal.jsonl"
    @property
    def quarantine(self) -> Path: return self.state / "quarantine.jsonl"
    @property
    def skip_list(self) -> Path: return self.state / "skip-list.jsonl"   # path + reason only
    @property
    def rules(self) -> Path: return self.state / "rules.json"            # learned from quarantine answers
    @property
    def ingest_lock(self) -> Path: return self.state / "ingest.lock"     # one ingest at a time; holds the owner's PID
    @property
    def card_log(self) -> Path: return self.state / "cards.jsonl"        # one line per card saved: entry, date
    @property
    def watcher_state(self) -> Path: return self.state / "watcher.json"  # the last pass: when, what it found
    @property
    def logs(self) -> Path: return self.root / "logs"
    @property
    def outbound_log(self) -> Path: return self.logs / "outbound.jsonl"  # every request that left
    @property
    def sent_log(self) -> Path: return self.logs / "sent.jsonl"          # every mail or invite sent after a yes
    @property
    def idea_runs(self) -> Path: return self.state / "idea-runs.jsonl"   # stage runs, for the daily budget

    # -- rebuildable caches (git-ignored) --------------------------------------
    @property
    def index(self) -> Path: return self.root / "index"
    @property
    def index_manifest(self) -> Path: return self.index / "manifest.json"
    @property
    def cache(self) -> Path: return self.root / ".cache"
    @property
    def http_cache(self) -> Path: return self.cache / "http"
    @property
    def http_state(self) -> Path: return self.cache / "http-state.json"  # cross-process pacing and budgets
    @property
    def library_map(self) -> Path: return self.cache / "library-map.jsonl"   # entry id -> slug (store.py)
    @property
    def entries_cache(self) -> Path: return self.cache / "entries.jsonl"     # parsed entries for a full pass (store.py)
    @property
    def venue_cache(self) -> Path: return self.cache / "ccfddl"              # allconf.json, allacc.json
    @property
    def fulltext_cache(self) -> Path: return self.cache / "fulltext"

    def entry_dir(self, slug: str) -> Path:
        return self.library / slug

    def ensure(self) -> "DataPaths":
        for p in (self.root, self.library, self.state, self.logs, self.index, self.cache):
            p.mkdir(parents=True, exist_ok=True)
        gi = self.root / ".gitignore"
        if not gi.exists():
            gi.write_text("index/\n.cache/\n", encoding="utf-8", newline="\n")
        return self


def resolve_data_dir(cli_value: str | None = None) -> DataPaths:
    """`--data-dir` wins, then the pointer file. Raises NotSetUp when neither exists."""
    if cli_value:
        return DataPaths(Path(cli_value).expanduser().resolve())
    pointer = read_json(pointer_file(), default=None)
    if pointer and pointer.get("data_dir"):
        root = Path(pointer["data_dir"])
        if root.exists():
            return DataPaths(root)
        raise NotSetUp(f"The data folder {root} no longer exists.",
                       "Run /brutal-scholar:setup to point at the folder's new place.")
    raise NotSetUp()


def write_pointer(data_dir: Path) -> None:
    write_json_atomic(pointer_file(), {"data_dir": str(Path(data_dir).resolve()).replace("\\", "/")})
