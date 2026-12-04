"""Doctor: is everything brutal-scholar needs in place? WORKSTREAM F owns this file.

`run_checks()` returns a list of checks, each `{"id", "status", "detail", "fix"}`
with status pass, warn or fail, plus an overall status. Rules:

* Doctor never contacts the network and never loads the embedding model.
* It never reads the VALUE of a key-like environment variable. It reports NAMES.
* Every look at the machine goes through a field of `Probes`, so tests fake each one.
* Only the standard library is imported at module level, so doctor still runs
  when a dependency is broken. Each library is imported inside its own check.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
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
                          "of your subscription.",
                          "Unset ANTHROPIC_API_KEY in the shell or profile that starts Claude Code."))
    else:
        out.append(_check("anthropic-api-key", PASS, "ANTHROPIC_API_KEY is not set."))
    return out


def guess_harness(names: list[str]) -> tuple[str, list[str]]:
    """("claude-code" | "other", the variable names that say so). A guess from names alone."""
    evidence = sorted(n for n in names
                      if n.upper() == "CLAUDECODE" or n.upper().startswith(("CLAUDE_CODE_", "CLAUDE_PLUGIN_",
                                                                             "CLAUDE_PROJECT_")))
    harness = "claude-code" if evidence else "other"
    keyish = set(key_like_names({e: "" for e in evidence}))
    return harness, [n for n in evidence if n not in keyish]


def check_harness(p: Probes) -> tuple[dict, str, str]:
    harness, evidence = guess_harness(p.environ_names())
    if harness == "claude-code":
        detail = ("Running under Claude Code: full edition. Every part of brutal-scholar can run here."
                  + (f" Seen: {', '.join(evidence[:3])}." if evidence else ""))
        return _check("harness", PASS, detail), harness, "full"
    detail = ("No Claude Code session was detected (a guess from variable names): lite edition. The command "
              "and library search work in any shell; the persona panel, the board, connectors and "
              "background runs need Claude Code.")
    return _check("harness", PASS, detail), harness, "lite"


# --- the whole run -----------------------------------------------------------------------------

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
    checks += check_keys(p)
    harness_check, harness, edition = check_harness(p)
    checks.append(harness_check)
    counts = {s: sum(1 for c in checks if c["status"] == s) for s in (PASS, WARN, FAIL)}
    status = FAIL if counts[FAIL] else WARN if counts[WARN] else PASS
    return {"status": status, "summary": counts, "harness": harness,
            "edition": f"{edition} edition", "data_dir": show(root) if root is not None else None,
            "checks": checks}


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
