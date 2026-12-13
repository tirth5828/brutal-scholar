"""Doctor: is everything brutal-scholar needs in place? WORKSTREAM J owns this file.

`run_checks()` returns a list of checks, each `{"id", "status", "detail", "fix"}`
with status pass, warn or fail, plus an overall status and a few notes on what
only Claude itself can show (connectors, the sign-in). Rules:

* Doctor never contacts the network and never loads the embedding model.
* It never reads the VALUE of a key-like environment variable. It reports NAMES.
* Every look at the machine goes through a field of `Probes`, so tests fake each one.
  The checks of the data folder's own files read those files directly.
* Only the standard library is imported at module level, so doctor still runs
  when a dependency is broken. Each library is imported inside its own check, and
  a check that raises becomes a warning, never a crash.
* No idea title, seed, draft text or review finding is ever read into a check:
  ideas are counted by id and state, and files by name and time only.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import __version__
from .errors import UsageError
from .fsutil import read_json, read_text, write_text_atomic
from .hygiene import key_like_names
from .paths import DataPaths, app_home, installed_version_file, models_dir, pointer_file

PASS, WARN, FAIL = "pass", "warn", "fail"

REQUIRED_PYTHON = (3, 12)
MIN_FREE_BYTES = 2 * 1024 ** 3

SETUP = "/brutal-scholar:setup"
# The install line is run from INSIDE the package folder and installs `.`: uv reads a
# path given as the package as a requirement string and splits it at a space, so a plugin
# folder under "C:/Users/Jane Doe/..." fails when its path is passed. `.` has no space.
# `<plugin root>` is where the harness keeps the plugin. The setup skill fills it in.
REINSTALL = "uv tool install --python 3.12 --force -c constraints.txt ."
REINSTALL_FOLDER = "<plugin root>/python"
REINSTALL_FIX = (f"Run {SETUP} (it reinstalls the command). By hand: change into the folder "
                 f"`{REINSTALL_FOLDER}` first, then run `{REINSTALL}`")

# (module to import, distribution name). The libraries the command cannot work without.
CORE_LIBRARIES = (("pypdf", "pypdf"), ("lancedb", "lancedb"), ("pyarrow", "pyarrow"),
                  ("fastembed", "fastembed"), ("numpy", "numpy"), ("yaml", "pyyaml"),
                  ("bs4", "beautifulsoup4"), ("rapidfuzz", "rapidfuzz"))

_VERSION_OK = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,39}$")

VENUE_CACHE_DAYS = 7          # `venue refresh` fetches ccfddl again after this many days
DEADLINE_WARN_DAYS = 7        # a watched date this close is a warning
DEADLINE_LOOK_DAYS = 14       # how far ahead doctor lists watched dates
SEED_WAIT_DAYS = 3            # a seed waiting longer than this suggests the idea runner is not running

# The harnesses doctor can tell apart, from environment variable NAMES only.
HARNESS_NAMES = {"claude-code": "Claude Code", "cursor": "Cursor", "codex": "Codex", "other": "another harness"}
LITE_WORKS = "library search, a single-agent review and the submission checklist"
LITE_NEEDS_CLAUDE = "the persona panel, the board, the connectors and background runs need Claude Code"

NOTES = (
    {"id": "connectors",
     "detail": "Doctor cannot see Claude's connectors and never probes them. In Claude Code, run /mcp and look "
               "for Gmail and Google Calendar (the collaboration skills need them). The board is published as a "
               "private artifact when the session has an artifacts tool; without one it stays a local file."},
    {"id": "sign-in",
     "detail": "Doctor does not read Claude's sign-in. In Claude Code, /status shows the account. Background idea "
               "runs (`claude -p`) use that subscription, unless ANTHROPIC_API_KEY is set where they run: then "
               "they bill that API account."},
)


# --- pure helpers (shared with `config init`) --------------------------------------------------

def show(path) -> str:
    """A path as text, with forward slashes."""
    return str(path).replace("\\", "/")


def git_root_above(path: Path) -> Path | None:
    """The nearest folder ABOVE `path` that is a git working tree, or None.

    The data folder is a git repository of its own, so its own `.git` does not
    count. Reads the file system only; git itself is never run.
    """
    for parent in Path(path).resolve().parents:
        try:
            if (parent / ".git").exists():
                return parent
        except OSError:
            continue
    return None


def plugin_dir_at_or_above(path: Path) -> Path | None:
    """The plugin (or marketplace) folder that holds `path`, or None.

    A plugin's install folder is replaced on every update, so nothing the
    researcher owns may live there.
    """
    resolved = Path(path).resolve()
    for folder in (resolved, *resolved.parents):
        try:
            if (folder / ".claude-plugin").is_dir():
                return folder
        except OSError:
            continue
    parts = [p.casefold() for p in resolved.parts]
    for i in range(len(parts) - 1):
        if parts[i] == ".claude" and parts[i + 1] == "plugins":
            return Path(*resolved.parts[: i + 2])
    return None


def synced_folder_name(path: Path) -> str | None:
    """"OneDrive", "Dropbox", "iCloud" or "Google Drive" when the path is inside one, else None."""
    for part in Path(path).parts:
        p = part.casefold()
        if p.startswith("onedrive"):
            return "OneDrive"
        if p.startswith("dropbox"):
            return "Dropbox"
        if "icloud" in p or p in ("mobile documents", "com~apple~clouddocs"):
            return "iCloud"
        if p.startswith("google drive") or p.startswith("googledrive"):
            return "Google Drive"
    return None


def human_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} B"


def _short(text: str, limit: int = 300) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --- the real probes ---------------------------------------------------------------------------

def _python_version() -> tuple:
    return tuple(sys.version_info[:3])


def _import_version(module: str, dist: str) -> str:
    """Import `module` and return its version. Raises whatever the import raises."""
    import importlib
    import importlib.metadata
    mod = importlib.import_module(module)
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return str(getattr(mod, "__version__", "unknown"))


def _environ_names() -> list[str]:
    """Names of the environment variables this process was started with. Values are never read.

    The command removes key-like variables from its own environment before any
    other work (`hygiene.scrub`), so `os.environ` no longer holds them by the
    time doctor runs. The interpreter keeps the dictionary it built at startup
    (`nt.environ` on Windows, `posix.environ` elsewhere); only its keys are read here.
    """
    from .hygiene import SCRUBBED
    names = {str(n) for n in os.environ} | set(SCRUBBED)   # what scrub() removed, by name
    for module in ("nt", "posix"):                         # belt and braces: the startup snapshot
        try:
            raw = getattr(__import__(module), "environ", {})
        except ImportError:
            continue
        for key in raw:
            names.add(os.fsdecode(key) if isinstance(key, bytes) else str(key))
    if sys.platform == "win32":          # names are case-insensitive there: keep one spelling of each
        by_upper: dict[str, str] = {}
        for n in sorted(names):
            by_upper.setdefault(n.upper(), n)
        names = set(by_upper.values())
    return sorted(names)


def _installed_version() -> str | None:
    try:
        return read_text(installed_version_file()).strip() or None
    except OSError:
        return None


def _data_dir(cli_value: str | None = None) -> Path | None:
    """`--data-dir`, else the folder the pointer names (it may no longer exist), else None."""
    if cli_value:
        return Path(cli_value).expanduser().resolve()
    try:
        pointer = read_json(pointer_file(), default=None)
    except (OSError, ValueError):
        return None
    if isinstance(pointer, dict) and pointer.get("data_dir"):
        return Path(str(pointer["data_dir"]))
    return None


def _is_writable(folder: Path) -> bool:
    try:
        with tempfile.NamedTemporaryFile(dir=str(folder), prefix=".doctor-", suffix=".tmp"):
            pass
        return True
    except OSError:
        return False


def _disk_free(path: Path) -> int:
    path = Path(path)
    for candidate in (path, *path.parents):
        if candidate.exists():
            return shutil.disk_usage(str(candidate)).free
    raise OSError(f"no existing folder at or above {path}")


def _long_paths() -> bool | None:
    """Windows' LongPathsEnabled setting: True, False (0 or absent), or None when it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            value, _ = winreg.QueryValueEx(key, "LongPathsEnabled")
        return bool(value)
    except FileNotFoundError:
        return False
    except (OSError, ImportError):
        return None


def _model_info() -> dict | None:
    """Where the embedding model sits and how big it is, or None when it is not there.

    Looks for an ONNX file under the app home's model folder. Nothing is loaded.
    """
    root = models_dir()
    if not root.is_dir():
        return None
    total, found = 0, False
    for folder, _dirs, files in os.walk(root):
        for name in files:
            p = Path(folder) / name
            if name.lower().endswith(".onnx"):
                found = True
            try:
                if not p.is_symlink():
                    total += p.stat().st_size
            except OSError:
                pass
    return {"path": show(root), "bytes": total} if found else None


def _expected_embedder() -> str | None:
    """The fingerprint the index should carry, when it can be known WITHOUT loading the model."""
    try:
        from . import embed
    except Exception:
        return None
    if os.environ.get("BRUTAL_SCHOLAR_EMBEDDER", "").lower() == "fake":
        return getattr(getattr(embed, "FakeEmbedder", None), "fingerprint", None)
    expected = getattr(embed, "expected_fingerprint", None)      # optional helper; used when it exists
    try:
        return expected() if callable(expected) else None
    except Exception:
        return None


def _index_state(paths: DataPaths) -> dict:
    """{"state": "empty" | "missing" | "stale" | "fresh", "detail": ...} from the plain files.

    Reads the manifest and looks for the table folder. The index is not opened
    and the embedding model is not loaded (loading it could start a download).
    """
    entries = 0
    try:
        entries = sum(1 for d in paths.library.iterdir() if (d / "entry.md").is_file())
    except OSError:
        pass
    try:
        manifest = read_json(paths.index_manifest, default=None)
    except (OSError, ValueError):
        manifest = None
    table = paths.index / "lance" / "chunks.lance"
    if not manifest or not table.exists():
        if entries == 0:
            return {"state": "empty", "detail": "The library has no entries yet, so there is nothing to index."}
        return {"state": "missing", "detail": f"The library has {entries} entries and no search index."}
    try:
        from .contracts import EMBED_DIM, RECIPE
    except Exception as exc:
        return {"state": "stale", "detail": f"The index recipe could not be read ({_short(exc, 120)})."}
    if manifest.get("recipe") != RECIPE or manifest.get("dim") != EMBED_DIM:
        return {"state": "stale", "detail": f"The index was built with recipe {manifest.get('recipe')!r}; "
                                            f"this version uses {RECIPE!r}."}
    expected = _expected_embedder()
    if expected and manifest.get("embedder") != expected:
        return {"state": "stale", "detail": f"The index was built with the model {manifest.get('embedder')!r}; "
                                            f"this version uses {expected!r}."}
    return {"state": "fresh", "detail": f"{manifest.get('entries', '?')} entries, {manifest.get('rows', '?')} rows."}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _can_append(path: Path) -> bool:
    """Whether `path` (an existing log) can be opened for appending. Nothing is written."""
    try:
        with open(path, "ab"):
            pass
        return True
    except OSError:
        return False


def _persona_state(paths: DataPaths | None, config=None) -> dict:
    """The persona files: which folder the built-ins come from, and every problem found.

    `invalid` lists problems with the plugin's own agent files (Claude Code starts the
    persona subagents from them); `problems` lists custom personas and model overrides
    that were skipped. Nothing outside the agent files and `<data>/personas/` is read.
    """
    from . import personas as ps
    from .errors import BSError
    from .fsutil import read_text as _read
    invalid: list[str] = []
    folder_seen = None
    for origin, folder in ps.agent_folders():
        if not folder.is_dir():
            continue
        folder_seen = (origin, folder)
        for name in ps.ROSTER:
            f = folder / f"{name}.md"
            if not f.is_file():
                invalid.append(f"agents/{name}.md is missing")
                continue
            try:
                ps.parse_persona(_read(f), name, source="built-in")
            except (BSError, OSError, UnicodeError) as exc:
                invalid.append(f"agents/{name}.md: {_short(getattr(exc, 'message', exc), 160)}")
        break
    roster = ps.load_roster(paths, config)
    return {"origin": roster.origin, "folder": show(folder_seen[1]) if folder_seen else None,
            "builtins": sum(1 for p in roster.personas if p.source == "built-in"),
            "custom": sum(1 for p in roster.personas if p.source == "custom"),
            "invalid": invalid, "problems": list(roster.problems)}


@dataclass
class Probes:
    """Every look at the machine. Replace any field in a test to fake that look."""
    platform: str = sys.platform
    python_version: Callable[[], tuple] = _python_version
    import_version: Callable[[str, str], str] = _import_version
    which: Callable[[str], str | None] = shutil.which
    environ_names: Callable[[], list[str]] = _environ_names
    package_version: Callable[[], str] = lambda: __version__
    installed_version: Callable[[], str | None] = _installed_version
    data_dir: Callable[[str | None], Path | None] = _data_dir
    is_writable: Callable[[Path], bool] = _is_writable
    git_root_above: Callable[[Path], Path | None] = git_root_above
    plugin_dir: Callable[[Path], Path | None] = plugin_dir_at_or_above
    disk_free: Callable[[Path], int] = _disk_free
    long_paths: Callable[[], bool | None] = _long_paths
    model_info: Callable[[], dict | None] = _model_info
    index_state: Callable[[DataPaths], dict] = _index_state
    libraries: tuple = field(default=CORE_LIBRARIES)
    now: Callable[[], datetime] = _now
    personas: Callable[..., dict] = _persona_state
    can_append: Callable[[Path], bool] = _can_append


# --- the checks --------------------------------------------------------------------------------

def _check(id: str, status: str, detail: str, fix: str = "") -> dict:
    return {"id": id, "status": status, "detail": detail, "fix": fix if status != PASS else ""}


def check_python(p: Probes) -> dict:
    v = tuple(p.python_version())
    text = ".".join(str(x) for x in v)
    if v[:2] == REQUIRED_PYTHON:
        return _check("python", PASS, f"Python {text}.")
    return _check("python", FAIL, f"Python {text}; brutal-scholar is built and pinned for Python 3.12.", REINSTALL_FIX)


def check_libraries(p: Probes) -> list[dict]:
    out = []
    for module, dist in p.libraries:
        try:
            out.append(_check(f"lib-{dist}", PASS, f"{dist} {p.import_version(module, dist)}."))
        except Exception as exc:      # a broken library is a finding, never a crash
            out.append(_check(f"lib-{dist}", FAIL,
                              f"{dist} does not import: {type(exc).__name__}: {_short(exc, 200)}", REINSTALL_FIX))
    return out


def check_tool(p: Probes, name: str) -> dict:
    where = p.which(name)
    if where:
        return _check(name, PASS, f"{name} is on PATH at {show(where)}.")
    if name == "uv":
        return _check("uv", WARN, "uv is not on PATH. It installs and updates the brutal-scholar command.",
                      "Install uv (https://docs.astral.sh/uv/getting-started/installation/), then open a new terminal.")
    return _check(name, WARN, f"{name} is not on PATH. The data folder is kept as a git repository, "
                              "which gives it a history you can undo.",
                  f"Install {name} (https://git-scm.com/downloads), then run `git init` in the data folder.")


def check_command(p: Probes) -> dict:
    where = p.which("brutal-scholar")
    if where:
        return _check("command", PASS, f"The brutal-scholar command is on PATH at {show(where)}.")
    return _check("command", FAIL, "The brutal-scholar command is not on PATH, so the skills cannot call it.",
                  f"Run {SETUP}. If it was installed a moment ago, open a new terminal, or run "
                  "`uv tool update-shell` to put uv's tool folder on PATH.")


def check_installed_version(p: Probes) -> dict:
    package, marked = p.package_version(), p.installed_version()
    if marked == package:
        return _check("installed-version", PASS, f"The installed command is version {package}.")
    if not marked:
        return _check("installed-version", WARN,
                      f"No installed version is recorded (this command is {package}).", REINSTALL_FIX)
    return _check("installed-version", WARN,
                  f"The recorded installed version is {marked}, but this command is {package}.", REINSTALL_FIX)


def check_data_folder(p: Probes, cli_value: str | None = None) -> tuple[list[dict], Path | None]:
    """The data folder checks, and the folder when it exists."""
    root = p.data_dir(cli_value)
    if root is None:
        return [_check("data-folder", WARN, "No data folder is configured yet.",
                       f"Run {SETUP} to choose one (the default is ~/brutal-scholar-data).")], None
    if not root.is_dir():
        return [_check("data-folder", FAIL, f"The data folder {show(root)} does not exist.",
                       f"Run {SETUP} to point at the folder's new place.")], None
    out = [_check("data-folder", PASS, f"The data folder is {show(root)}.")]
    if p.is_writable(root):
        out.append(_check("data-folder-writable", PASS, "The data folder can be written."))
    else:
        out.append(_check("data-folder-writable", FAIL, f"The data folder {show(root)} cannot be written.",
                          "Fix the folder's permissions, or choose another folder with " + SETUP + "."))
    service = synced_folder_name(root)
    if service:
        out.append(_check("data-folder-synced", WARN,
                          f"The data folder is inside {service}. Synced folders lock index files while they "
                          "upload, which breaks searches and index updates.",
                          f"Move the data folder outside {service} and rerun {SETUP}."))
    else:
        out.append(_check("data-folder-synced", PASS, "The data folder is not in a synced folder."))
    plugin, repo = p.plugin_dir(root), p.git_root_above(root)
    if plugin:
        out.append(_check("data-folder-in-repo", FAIL,
                          f"The data folder is inside the plugin folder {show(plugin)}, which is replaced on "
                          "every update.", f"Move it outside and rerun {SETUP}."))
    elif repo:
        out.append(_check("data-folder-in-repo", FAIL,
                          f"The data folder is inside another git repository ({show(repo)}). Your library and "
                          "ideas could be committed and pushed with that repository.",
                          f"Move it outside every repository and rerun {SETUP}."))
    else:
        out.append(_check("data-folder-in-repo", PASS, "The data folder is outside every other repository."))
    return out, root


def check_disk_space(p: Probes, where: Path) -> dict:
    try:
        free = int(p.disk_free(where))
    except OSError as exc:
        return _check("disk-space", WARN, f"Free disk space could not be read: {_short(exc, 120)}",
                      "Check the drive by hand; brutal-scholar needs about 0.5 GB.")
    if free < MIN_FREE_BYTES:
        return _check("disk-space", WARN, f"{human_size(free)} free on the drive of {show(where)}; "
                                          "under 2 GB, the model, the index and extracted text may not fit.",
                      "Free some space, or move the data folder to a drive with more room.")
    return _check("disk-space", PASS, f"{human_size(free)} free on the drive of {show(where)}.")


def check_long_paths(p: Probes) -> dict:
    if p.platform != "win32":
        return _check("long-paths", PASS, "Not Windows: there is no path length limit to set.")
    enabled = p.long_paths()
    if enabled:
        return _check("long-paths", PASS, "Windows long paths are enabled.")
    state = "off" if enabled is False else "unknown (the registry value could not be read)"
    return _check("long-paths", WARN,
                  f"The Windows long-path setting (LongPathsEnabled) is {state}. Paths over 260 characters "
                  "can fail for entries with long titles.",
                  "Keep the data folder path short, or in an administrator PowerShell run: New-ItemProperty "
                  "-Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\FileSystem' -Name LongPathsEnabled "
                  "-Value 1 -PropertyType DWORD -Force")


def check_model(p: Probes) -> dict:
    info = p.model_info()
    if info:
        return _check("embedding-model", PASS,
                      f"The embedding model is in {info.get('path')} ({human_size(int(info.get('bytes') or 0))}).")
    return _check("embedding-model", WARN,
                  "The embedding model is not downloaded yet (about 67 MB, once). Search by meaning needs it.",
                  "Run `brutal-scholar models pull`.")


def check_index(p: Probes, root: Path) -> dict:
    try:
        state = p.index_state(DataPaths(root))
    except Exception as exc:
        return _check("index", WARN, f"The index status could not be read: {_short(exc, 160)}",
                      "Run `brutal-scholar index sync`.")
    name, detail = state.get("state"), state.get("detail", "")
    if name == "fresh":
        return _check("index", PASS, f"The search index is fresh. {detail}".strip())
    if name == "empty":
        return _check("index", PASS, detail or "Nothing to index yet.")
    label = "missing" if name == "missing" else "stale"
    return _check("index", WARN, f"The search index is {label}. {detail}".strip(),
                  "Run `brutal-scholar index sync` (it rebuilds the index from the plain files).")


def check_keys(p: Probes) -> list[dict]:
    """Key-like variables, by NAME only. brutal-scholar is key-free and never reads their values."""
    names = key_like_names({n: "" for n in p.environ_names()})
    out = []
    if names:
        out.append(_check("key-variables", WARN,
                          f"{len(names)} key-like environment variable(s) are set: {', '.join(names)}. "
                          "brutal-scholar never reads them and removes them from its own process; other "
                          "tools in the same session can still see them.",
                          "Nothing is needed for brutal-scholar. Unset any you do not want other tools to use."))
    else:
        out.append(_check("key-variables", PASS, "No key-like environment variables are set."))
    if any(n.upper() == "ANTHROPIC_API_KEY" for n in names):
        out.append(_check("anthropic-api-key", WARN,
                          "ANTHROPIC_API_KEY is set: headless and background runs would bill that key instead "
                          "of your subscription. That includes the idea runner's `claude -p` runs.",
                          "Unset ANTHROPIC_API_KEY in the shell or profile that starts Claude Code. The script the "
                          "brutal-scholar:idea-runner skill writes removes it for its own runs."))
    else:
        out.append(_check("anthropic-api-key", PASS, "ANTHROPIC_API_KEY is not set."))
    return out


# --- the data folder's own records ---------------------------------------------------------------

def _days(seconds: float) -> int:
    return max(0, int(seconds // 86400))


def _day_text(dt: datetime) -> str:
    return dt.astimezone().strftime("%Y-%m-%d %H:%M")


def check_config(paths: DataPaths):
    """(the check, the Config to use for the other checks: defaults when the file is missing or broken)."""
    from .config import Config
    try:
        raw = read_json(paths.config, default=None)
    except (OSError, ValueError) as exc:
        return _check("config", FAIL, f"config.json in the data folder does not parse: {_short(exc, 160)}",
                      "Fix the file by hand, or move it aside and rerun " + SETUP + " (it writes a new one; "
                      "the library is kept)."), Config()
    if raw is None:
        return _check("config", WARN, "The data folder has no config.json: setup did not finish here.",
                      f"Run {SETUP}."), Config()
    if not isinstance(raw, dict):
        return _check("config", FAIL, "config.json in the data folder is not a settings object.",
                      "Move it aside and rerun " + SETUP + "."), Config()
    try:
        cfg = Config.from_dict(raw)
    except (TypeError, ValueError) as exc:
        return _check("config", FAIL, f"config.json holds a setting this version cannot read: {_short(exc, 160)}",
                      "Rerun " + SETUP + " to write it again (every answer is kept where it can be)."), Config()
    return _check("config", PASS, "config.json is readable."), cfg


def check_personas(p: Probes, paths: DataPaths | None, cfg) -> dict:
    state = p.personas(paths, cfg)
    if state.get("invalid"):
        listed = "; ".join(state["invalid"][:4]) + ("; ..." if len(state["invalid"]) > 4 else "")
        return _check("personas", FAIL, f"The plugin's persona files are incomplete ({state.get('folder')}): "
                                        f"{listed}. The review and idea panels start their subagents from them.",
                      "Update the plugin (`claude plugin update brutal-scholar@brutal-scholar-marketplace`), or "
                      "uninstall and install it again.")
    where = (f"the plugin's agents folder {state['folder']}" if state.get("folder")
             else "the copy inside the command (the plugin's agents folder is not visible from this shell)")
    custom = int(state.get("custom") or 0)
    detail = (f"{state.get('builtins', 0)} built-in personas parse, from {where}"
              + (f"; {custom} custom persona(s) from the data folder" if custom else "") + ".")
    if state.get("problems"):
        listed = " ".join(state["problems"][:3]) + (" ..." if len(state["problems"]) > 3 else "")
        return _check("personas", WARN, f"{detail} Skipped: {listed}",
                      "See `brutal-scholar persona list`. Fix or remove the file named in personas/ of the data "
                      "folder, or set the model again with `brutal-scholar persona set-model`.")
    return _check("personas", PASS, detail)


def _watch_doc(paths: DataPaths):
    """(the watch list, None) or (None, the check that says why it cannot be read)."""
    from . import venues
    try:
        doc = venues.read_watch(paths)
    except venues.BadWatchList as exc:
        return None, _check("watch-list", FAIL, f"The deadline watch list cannot be read: {exc.message}", exc.fix)
    except OSError as exc:
        return None, _check("watch-list", FAIL, f"The deadline watch list cannot be read: {_short(exc, 160)}",
                            "Check the file's permissions (venues/watch.json in the data folder).")
    return doc, None


def check_watch_list(paths: DataPaths) -> tuple[dict, dict | None]:
    doc, bad = _watch_doc(paths)
    if bad:
        return bad, None
    n = len(doc["venues"])
    if n == 0:
        return _check("watch-list", PASS, "The deadline watch list is empty. The brutal-scholar:deadline-watch "
                                          "skill adds venues."), doc
    return _check("watch-list", PASS, f"The deadline watch list is readable and holds {n} venue edition(s)."), doc


def check_venue_cache(p: Probes, paths: DataPaths, cfg, watched: int) -> dict:
    meta_file = paths.venue_cache / "meta.json"
    damaged = _check("venue-cache", WARN, "The cached ccfddl venue data is damaged.",
                     "Run `brutal-scholar venue refresh --force` (it fetches a fresh copy).")
    try:
        meta = read_json(meta_file, default=None)
    except (OSError, ValueError):
        return damaged
    if meta is not None and not isinstance(meta, dict):
        return damaged
    if meta is None:
        if watched:
            return _check("venue-cache", WARN, "ccfddl's venue data is not cached, so the watch list cannot be "
                                               "checked for extended deadlines.", "Run `brutal-scholar venue refresh`.")
        return _check("venue-cache", PASS, "ccfddl's venue data is not fetched yet; the venue skills fetch it when "
                                           "first used.")
    try:
        fetched = datetime.fromtimestamp(float(meta.get("fetched_epoch")), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return _check("venue-cache", WARN, "The cached ccfddl venue data has no fetch time.",
                      "Run `brutal-scholar venue refresh --force`.")
    age = _days((p.now() - fetched).total_seconds())
    when = f"fetched {age} day(s) ago ({fetched.date().isoformat()})"
    if age <= VENUE_CACHE_DAYS:
        return _check("venue-cache", PASS, f"ccfddl's venue data was {when}.")
    offline = " The data folder is set to offline, so nothing fetches it again." if getattr(cfg, "offline", False) else ""
    return _check("venue-cache", WARN, f"ccfddl's venue data was {when}. Deadlines are often extended, so its "
                                       f"dates may be out of date.{offline}",
                  "Run `brutal-scholar venue refresh`, then `brutal-scholar venue watch check` to record any change.")


def check_deadlines(p: Probes, paths: DataPaths, doc: dict | None) -> dict:
    from . import venues
    if doc is None:
        return _check("deadlines", WARN, "The watched dates could not be read (see the watch-list check).",
                      "Fix the watch list first.")
    if not doc["venues"]:
        return _check("deadlines", PASS, "No venue is watched, so no date is approaching.")
    today = p.now().astimezone().date()
    near = venues.watch_check(paths, None, DEADLINE_LOOK_DAYS, today)["approaching"]
    if not near:
        return _check("deadlines", PASS, f"No watched date in the next {DEADLINE_LOOK_DAYS} days.")
    first = near[0]
    what = f"{first['key']} {first['year']} {first['name']} on {first['date']} ({first['days_left']} day(s))"
    detail = f"{len(near)} watched date(s) in the next {DEADLINE_LOOK_DAYS} days; the first: {what}."
    if first["days_left"] <= DEADLINE_WARN_DAYS:
        return _check("deadlines", WARN, detail,
                      f"See them all with `brutal-scholar venue watch check --days {DEADLINE_LOOK_DAYS}`, and "
                      "confirm each on the venue's own dates page.")
    return _check("deadlines", PASS, detail)


def check_drop_folder(paths: DataPaths, cfg) -> dict:
    raw = str(getattr(cfg, "drop_folder", "") or "").strip()
    channel = str(getattr(cfg, "capture_channel", "") or "")
    if not raw:
        if channel == "shortcut":      # the demo folder is set up this way: a hint, not a fault
            return _check("drop-folder", PASS, "No drop folder is set yet. The capture channel is the phone "
                                               "shortcut: when the phone is set up, point at the folder it saves "
                                               'into with `brutal-scholar config set drop_folder "<folder>"`.')
        return _check("drop-folder", PASS, "No drop folder is set; ideas are captured from the chat.")
    folder = Path(raw).expanduser()
    folder = folder if folder.is_absolute() else paths.root / folder
    if folder.is_dir():
        return _check("drop-folder", PASS, f"The drop folder {show(folder)} is there.")
    return _check("drop-folder", WARN, f"The drop folder {show(folder)} is not there. Its sync app (iCloud, "
                                       "Dropbox) may not be running, so ideas from the phone wait on the phone.",
                  'Start the sync app, or set the folder again with `brutal-scholar config set drop_folder '
                  '"<folder>"`.')


def check_ideas(p: Probes, paths: DataPaths, cfg) -> list[dict]:
    """The inbox and the idea queue against the daily budget. Counts and ids only, never a seed's text."""
    from . import ideas
    q = ideas.queue(paths, cfg, p.now(), lambda message: None)
    waiting = q["waiting"]
    seeds = [w for w in waiting if w["kind"] == "inbox"]
    now = p.now()
    out = []
    if not seeds:
        out.append(_check("inbox", PASS, "No seed is waiting in the inbox or the drop folder."))
    else:
        oldest = ideas.parse_time(seeds[0].get("captured"))
        waited = _days((now - oldest).total_seconds()) if oldest else 0
        detail = f"{len(seeds)} seed(s) wait to be taken in; the oldest was captured {waited} day(s) ago."
        if waited > SEED_WAIT_DAYS:
            out.append(_check("inbox", WARN, detail,
                              "Research them with the brutal-scholar:idea-pipeline skill, or set up the "
                              "brutal-scholar:idea-runner skill to do it while you are away."))
        else:
            out.append(_check("inbox", PASS, detail))
    today = q["today"]
    started = [w for w in waiting if w.get("starts_run")]
    detail = (f"Today {today['full_runs_started']} of {today['budget']} full idea run(s) started; "
              f"{len(waiting)} item(s) wait ({len(started)} would start a new run).")
    if today["budget"] <= 0 and started:
        out.append(_check("idea-queue", WARN, detail + " The daily budget is 0, so no new run can start.",
                          "Set a budget, for example `brutal-scholar config set idea_daily_runs 3`."))
    elif started and not q["may_start_full_run"]:
        out.append(_check("idea-queue", PASS, detail + " Today's budget is spent; the rest wait for tomorrow."))
    else:
        out.append(_check("idea-queue", PASS, detail))
    return out


def _newest(files) -> float:
    best = 0.0
    for f in files:
        try:
            best = max(best, f.stat().st_mtime)
        except OSError:
            continue
    return best


def check_board(p: Probes, paths: DataPaths) -> dict:
    """When the board was last built, against the newest record it shows (file times only)."""
    root = paths.root
    newest = _newest([*root.glob("projects/*/project.md"), *root.glob("experiments/exp-*.md"),
                      paths.watch_list, *root.glob("ideas/idea-*/idea.md"), *root.glob("reviews/*/*/review.json")])
    built_file = paths.board / "board.json"
    try:
        built = built_file.stat().st_mtime
    except OSError:
        built = None
    if built is None:
        if not newest:
            return _check("board", PASS, "Nothing to show on the research board yet.")
        return _check("board", WARN, "The research board has never been built.",
                      "Run the brutal-scholar:board skill, or `brutal-scholar board build`.")
    when = _day_text(datetime.fromtimestamp(built, timezone.utc))
    if newest > built + 1:
        return _check("board", WARN, f"The research board was built {when}, before the latest change to your "
                                     f"records ({_day_text(datetime.fromtimestamp(newest, timezone.utc))}).",
                      "Rebuild it with `brutal-scholar board build`; the brutal-scholar:board skill also "
                      "republishes the artifact.")
    return _check("board", PASS, f"The research board was built {when} and is up to date.")


def check_outbound_log(p: Probes, paths: DataPaths) -> dict:
    """Every request that leaves is logged in logs/outbound.jsonl, every send in logs/sent.jsonl."""
    if not paths.logs.is_dir():
        if p.is_writable(paths.root):
            return _check("outbound-log", PASS, "The logs folder is created with the first request.")
        return _check("outbound-log", FAIL, "The logs folder is missing and the data folder cannot be written.",
                      "Fix the data folder's permissions.")
    if not p.is_writable(paths.logs):
        return _check("outbound-log", FAIL, "The logs folder cannot be written, so requests and sends could not "
                                            "be logged.", f"Fix the permissions of {show(paths.logs)}.")
    for log in (paths.outbound_log, paths.sent_log):
        if log.is_file() and not p.can_append(log):
            return _check("outbound-log", FAIL, f"logs/{log.name} cannot be written, so requests and sends could "
                                                "not be logged.",
                          f"Fix the file's permissions (is it read-only?): {show(log)}.")
    size = 0
    try:
        size = paths.outbound_log.stat().st_size
    except OSError:
        pass
    return _check("outbound-log", PASS, "The outbound log and the send log can be written"
                                        + (f" (outbound.jsonl: {human_size(size)})." if size else "."))


def check_watcher(paths: DataPaths) -> dict:
    """When the folder watcher last ran and what it found (state/watcher.json). Passes are optional:
    no pass yet is not a finding; only a pass that failed warns."""
    from .watcher import read_state
    last = read_state(paths)["last_pass"]
    if not last:
        return _check("watcher", PASS, "The folder watcher has not run here. It is optional; the "
                                       "brutal-scholar:library-watch skill schedules passes after a yes.")
    when = _short(last.get("finished") or last.get("started") or "at an unknown time", 40)
    ingest = last.get("ingest") if isinstance(last.get("ingest"), dict) else {}
    if last.get("outcome") == "error":
        why = _short(ingest.get("message") or "no reason was recorded", 200)
        return _check("watcher", WARN, f"The last watcher pass ({when}) failed: {why}",
                      _short(ingest.get("fix") or "", 300) or "Run `brutal-scholar watcher run --json` to see why.")
    seeds = last.get("seeds") if isinstance(last.get("seeds"), dict) else {}
    return _check("watcher", PASS, f"The last watcher pass finished {when} ({_short(last.get('outcome'), 20)}): "
                                   f"{ingest.get('new') or 0} new PDF(s), {len(seeds.get('moved') or [])} seed(s) "
                                   "moved to the inbox.")


def _guarded(id: str, fn, *args) -> list[dict]:
    """Run one check; anything it raises becomes a warning with that check's id."""
    try:
        out = fn(*args)
    except Exception as exc:          # a broken library or an odd file is a finding, never a crash
        return [_check(id, WARN, f"This check could not run: {type(exc).__name__}: {_short(exc, 200)}",
                       f"Run `brutal-scholar doctor` again; if it repeats, the brutal-scholar:report-issue skill "
                       "drafts an issue.")]
    return out if isinstance(out, list) else [out]


# --- harness and edition -------------------------------------------------------------------------

def guess_harness(names: list[str]) -> tuple[str, list[str]]:
    """("claude-code" | "cursor" | "codex" | "other", the variable names that say so). From names alone."""
    def seen(test) -> list[str]:
        return sorted(n for n in names if test(n.upper()))
    candidates = (
        ("claude-code", seen(lambda u: u == "CLAUDECODE" or u.startswith(("CLAUDE_CODE_", "CLAUDE_PLUGIN_",
                                                                           "CLAUDE_PROJECT_")))),
        ("cursor", seen(lambda u: u.startswith("CURSOR_"))),
        ("codex", seen(lambda u: u.startswith("CODEX_"))),
    )
    for harness, evidence in candidates:
        if evidence:
            keyish = set(key_like_names({e: "" for e in evidence}))
            return harness, [n for n in evidence if n not in keyish]
    return "other", []


def check_harness(p: Probes) -> tuple[dict, str, str]:
    harness, evidence = guess_harness(p.environ_names())
    seen = f" Seen: {', '.join(evidence[:3])}." if evidence else ""
    if harness == "claude-code":
        detail = "Running under Claude Code: full edition. Every part of brutal-scholar can run here." + seen
        return _check("harness", PASS, detail), harness, "full"
    if harness in ("cursor", "codex"):
        detail = (f"Running under {HARNESS_NAMES[harness]} (a guess from variable names): lite edition. "
                  f"{LITE_WORKS[0].upper() + LITE_WORKS[1:]} work here; {LITE_NEEDS_CLAUDE}." + seen)
        return _check("harness", PASS, detail), harness, "lite"
    detail = ("No Claude Code, Cursor or Codex session was detected (a guess from variable names): lite edition. "
              f"The command and {LITE_WORKS} work in any agent; {LITE_NEEDS_CLAUDE}.")
    return _check("harness", PASS, detail), harness, "lite"


# --- the whole run -----------------------------------------------------------------------------

def _record_checks(p: Probes, root: Path) -> list[dict]:
    """The checks of the data folder's records: config, personas, venues, ideas, board, logs."""
    paths = DataPaths(root)
    out: list[dict] = []
    box: dict = {"cfg": None, "doc": None}

    def config_step():
        check, box["cfg"] = check_config(paths)
        return check

    def watch_step():
        check, box["doc"] = check_watch_list(paths)
        return check

    out += _guarded("config", config_step)
    cfg = box["cfg"]          # None when config.json could not be read at all: every check copes
    out += _guarded("personas", check_personas, p, paths, cfg)
    out += _guarded("watch-list", watch_step)
    doc = box["doc"]
    out += _guarded("venue-cache", check_venue_cache, p, paths, cfg, len(doc["venues"]) if doc else 0)
    out += _guarded("deadlines", check_deadlines, p, paths, doc)
    out += _guarded("drop-folder", check_drop_folder, paths, cfg)
    out += _guarded("watcher", check_watcher, paths)
    out += _guarded("idea-queue", check_ideas, p, paths, cfg)
    out += _guarded("board", check_board, p, paths)
    out += _guarded("outbound-log", check_outbound_log, p, paths)
    return out


def run_checks(probes: Probes | None = None, data_dir: str | None = None) -> dict:
    """Run every check. Never raises for a failing check and never touches the network."""
    p = probes or Probes()
    checks: list[dict] = [check_python(p)]
    checks += check_libraries(p)
    checks += [check_tool(p, "uv"), check_tool(p, "git"), check_command(p), check_installed_version(p)]
    folder_checks, root = check_data_folder(p, data_dir)
    checks += folder_checks
    checks.append(check_disk_space(p, root if root is not None else app_home()))
    checks.append(check_long_paths(p))
    checks.append(check_model(p))
    if root is not None:
        checks.append(check_index(p, root))
        checks += _record_checks(p, root)
    else:
        checks += _guarded("personas", check_personas, p, None, None)
    checks += check_keys(p)
    harness_check, harness, edition = check_harness(p)
    checks.append(harness_check)
    counts = {s: sum(1 for c in checks if c["status"] == s) for s in (PASS, WARN, FAIL)}
    status = FAIL if counts[FAIL] else WARN if counts[WARN] else PASS
    notes = [dict(n) for n in NOTES] if harness == "claude-code" else [
        {"id": "connectors", "detail": f"Connectors, the board artifact and background runs need Claude Code; "
                                       f"this {HARNESS_NAMES[harness]} session has the lite edition."}]
    return {"status": status, "summary": counts, "harness": harness,
            "edition": f"{edition} edition", "data_dir": show(root) if root is not None else None,
            "checks": checks, "notes": notes}


# --- for an issue report: the home folder as ~ -------------------------------------------------

def _home_forms(home: str) -> list[str]:
    text = str(home).rstrip("/\\")
    forms = {text, text.replace("\\", "/"), text.replace("/", "\\")}
    return sorted((f for f in forms if len(f) > 1), key=len, reverse=True)


def redact_home(value, home: str | None = None):
    """`value` with the home folder written as ~ in every string, at any depth.

    For the issue report: a path under the user's home folder names the user. Only a
    whole folder name matches (C:/Users/jane does not touch C:/Users/janet).
    """
    home = str(home if home is not None else Path.home())
    flags = re.IGNORECASE if sys.platform == "win32" or re.match(r"^[A-Za-z]:", home) else 0
    pattern = re.compile("(?:" + "|".join(re.escape(f) for f in _home_forms(home)) + r")(?![^/\\\s'\"`),;:\]}])",
                         flags)

    def walk(v):
        if isinstance(v, str):
            return pattern.sub("~", v)
        if isinstance(v, dict):
            return {walk(k): walk(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [walk(x) for x in v]
        return v
    return walk(value)


def mark_installed(version: str, package_version: str | None = None) -> dict:
    """Record which version of the command is installed (the session-start hook reads this file).

    Refuses a version other than this command's own: recording it would hide an
    install that did not take.
    """
    version = (version or "").strip()
    package_version = package_version or __version__
    if not _VERSION_OK.match(version):
        raise UsageError(f"{version!r} is not a version.", "Pass the plugin's version, for example 0.1.0.")
    if version != package_version:
        raise UsageError(f"The command on PATH is version {package_version}, not {version}: "
                         "the install did not take.", REINSTALL_FIX)
    target = installed_version_file()
    write_text_atomic(target, version + "\n")
    return {"marked": version, "file": show(target)}
