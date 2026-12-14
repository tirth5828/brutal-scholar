"""config init | show | set | set-author | add-folder | add-bib | set-venue-constraints. WORKSTREAM J owns this file.

`init` is safe to rerun: it keeps what the config already holds and adds to it.
The data folder is refused inside another git working tree (the library and the
ideas could be pushed with that repository) and inside a plugin folder (replaced
on every update). `set-venue-constraints` writes the hard filters venue-finder
applies (`Config.venue_constraints`); a flag given as `none` removes that filter.
"""
import os
import re
from pathlib import Path

_ORCID = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
_OPENALEX_AUTHOR = re.compile(r"^A\d+$")
_NONE = ("", "none", "off", "clear")
CAPTURE_CHANNELS = ("chat", "shortcut", "remote", "email")
RANKS = ("A*", "A", "B", "C")          # CORE
CCF_RANKS = ("A", "B", "C")


def register(sub, common):
    p = sub.add_parser("config", parents=[common], help="the data folder and its settings")
    s = p.add_subparsers(dest="action", required=True)
    i = s.add_parser("init", parents=[common], help="create the data folder and point at it")
    i.add_argument("--paper-folder", action="append", default=[], help="a folder of papers to scan (repeatable)")
    i.add_argument("--bib", action="append", default=[], help="a local BibTeX file, read offline (repeatable)")
    i.add_argument("--git", action="store_true", help="make the data folder a git repository")
    i.add_argument("--no-pointer", action="store_true", help="do not write the pointer file (tests)")
    s.add_parser("show", parents=[common], help="print the data folder and its config")
    st = s.add_parser("set", parents=[common], help="set one scalar setting")
    st.add_argument("key")
    st.add_argument("value")
    a = s.add_parser("set-author", parents=[common], help="who the researcher is: decides what counts as their own paper")
    a.add_argument("--name", action="append", default=[],
                   help="a spelling the researcher publishes under (repeatable; replaces the stored list)")
    a.add_argument("--orcid", help="an ORCID iD, e.g. 0000-0002-1825-0097 (empty to clear)")
    a.add_argument("--openalex", help="an OpenAlex author ID, e.g. A5023888391 (empty to clear)")
    a.add_argument("--dblp", help="a dblp person ID, e.g. 65/9612 (empty to clear)")
    f = s.add_parser("add-folder", parents=[common], help="add a folder of papers to scan")
    f.add_argument("path")
    b = s.add_parser("add-bib", parents=[common], help="add a local BibTeX file (.bib or .bib.gz)")
    b.add_argument("path")
    v = s.add_parser("set-venue-constraints", parents=[common],
                     help="the hard filters venue-finder applies (merged into what is stored; none removes one)")
    v.add_argument("--within-days", metavar="N|none", help="a paper deadline within N days")
    v.add_argument("--rank-floor", metavar="A*|A|B|C|none", help="the lowest CORE rank accepted")
    v.add_argument("--ccf-floor", metavar="A|B|C|none", help="the lowest CCF rank accepted")
    v.add_argument("--virtual-required", metavar="yes|no", help="only venues that allow attending online")
    v.add_argument("--open-access", metavar="yes|no", help="only open-access venues (checked by hand: not in ccfddl)")
    v.add_argument("--max-fee-usd", metavar="N|none", help="the most you can pay to register (checked by hand)")
    v.add_argument("--clear", action="store_true", help="remove every stored constraint first")


def _norm(path) -> str:
    return str(Path(path).expanduser().resolve()).replace("\\", "/")


def _merge(existing: list, added: list, fold: bool = True) -> list:
    """`existing` plus what is new in `added`, order kept. `fold` compares without case."""
    key = (lambda x: x.casefold()) if fold else (lambda x: x)
    seen = {key(x) for x in existing}
    out = list(existing)
    for x in added:
        if key(x) not in seen:
            seen.add(key(x))
            out.append(x)
    return out


def _merge_paths(existing: list, added: list) -> list:
    return _merge(existing, added, fold=(os.name == "nt"))      # paths differ by case except on Windows


def _refuse_bad_location(root: Path) -> None:
    from ..doctor import git_root_above, plugin_dir_at_or_above, show
    from ..errors import UsageError
    plugin = plugin_dir_at_or_above(root)
    if plugin:
        raise UsageError(f"{show(root)} is inside the plugin folder {show(plugin)}, which is replaced on every update.",
                         "Choose a data folder outside it, for example ~/brutal-scholar-data.",
                         code="DATA_DIR_IN_PLUGIN")
    repo = git_root_above(root)
    if repo:
        raise UsageError(f"{show(root)} is inside the git repository at {show(repo)}. The library and the "
                         "ideas could be committed and pushed with that repository.",
                         "Choose a data folder outside every repository, for example ~/brutal-scholar-data.",
                         code="DATA_DIR_IN_REPO")


def _git_init(root: Path, ctx) -> str:
    """"present" | "created" | "missing" | "failed". Git is run only here, and only for `init --git`."""
    import shutil
    import subprocess
    if (root / ".git").exists():
        return "present"
    git = shutil.which("git")
    if not git:
        ctx.warn("git is not on PATH, so the data folder is not a repository yet. Install git and run "
                 "`git init` in the data folder to get a history you can undo.")
        return "missing"
    try:
        done = subprocess.run([git, "init", "--quiet"], cwd=str(root), capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        ctx.warn(f"`git init` could not run in the data folder: {type(exc).__name__}.")
        return "failed"
    if done.returncode != 0:
        ctx.warn("`git init` failed in the data folder: " + " ".join((done.stderr or "").split())[:200])
        return "failed"
    return "created"


def _init(args, ctx) -> dict:
    from ..config import load_config, save_config
    from ..fsutil import read_json
    from ..paths import DataPaths, default_data_dir, pointer_file, write_pointer
    root = Path(getattr(args, "data_dir", None) or default_data_dir()).expanduser().resolve()
    _refuse_bad_location(root)
    created = not root.exists()
    paths = DataPaths(root).ensure()
    cfg = load_config(paths)
    cfg.paper_folders = _merge_paths(cfg.paper_folders, [_norm(f) for f in args.paper_folder])
    cfg.bib_files = _merge_paths(cfg.bib_files, [_norm(f) for f in args.bib])
    save_config(paths, cfg)
    out = {"data_dir": _norm(root), "created": created, "config": cfg.to_dict()}
    if args.git:
        out["git"] = _git_init(root, ctx)
    if not args.no_pointer:
        try:
            before = (read_json(pointer_file(), default=None) or {}).get("data_dir")
        except (OSError, ValueError, AttributeError):
            before = None
        write_pointer(root)
        out["pointer"] = str(pointer_file()).replace("\\", "/")
        if before and before != out["data_dir"]:
            out["previous_data_dir"] = before
            ctx.warn(f"The data folder was {before}; it is now {out['data_dir']}. Nothing was moved or deleted.")
    return out


def _set(args, paths, cfg) -> dict:
    from ..config import Config, save_config
    from ..errors import UsageError
    d = cfg.to_dict()
    scalars = [k for k, v in d.items() if not isinstance(v, (dict, list)) and k != "schema"]
    if args.key not in scalars:
        raise UsageError(f"Cannot set {args.key!r} this way.", "Scalar settings only: " + ", ".join(scalars) +
                         ". Use set-author, add-folder and add-bib for the others.")
    old = d[args.key]
    if args.key == "embed_threads":           # a number, or none to let the model use every core
        word = args.value.strip().lower()
        if word in ("", "none", "auto", "all", "0"):
            new = None
        elif word.isdigit():
            new = int(word)
        else:
            raise UsageError(f"embed_threads needs a whole number or none, not {args.value!r}.",
                             "For example: brutal-scholar config set embed_threads 4")
    elif args.key == "panel_cap":             # the same rule as `persona cap`
        from ..personas import parse_cap
        new = parse_cap(args.value)
    elif args.key == "capture_channel":
        word = args.value.strip().lower()
        new = "" if word in _NONE else word
        if new and new not in CAPTURE_CHANNELS:
            raise UsageError(f"capture_channel is one of {', '.join(CAPTURE_CHANNELS)}, not {args.value!r}.",
                             "For example: brutal-scholar config set capture_channel shortcut")
    elif args.key == "drop_folder":
        word = args.value.strip()
        new = "" if word.lower() in _NONE else _norm(word)
    elif args.key == "idea_daily_runs":
        word = args.value.strip()
        if not re.fullmatch(r"[0-9]+", word):       # ASCII digits: str.isdigit() takes "²", which int() refuses
            raise UsageError(f"idea_daily_runs is a whole number of full idea runs a day, not {args.value!r}.",
                             "For example: brutal-scholar config set idea_daily_runs 3  (0 pauses new runs)")
        new = int(word)
    elif args.key == "idea_run_subagent_cap":
        word = args.value.strip()
        if not re.fullmatch(r"[0-9]+", word) or int(word) < 1:
            raise UsageError(f"idea_run_subagent_cap is a whole number of subagent calls, at least 1, not "
                             f"{args.value!r}.",
                             "It caps one idea's run, all stages together. For example: brutal-scholar config set "
                             "idea_run_subagent_cap 120  (the default; a typical full run makes 90 to 110)")
        new = int(word)
    elif isinstance(old, bool):
        word = args.value.strip().lower()
        if word not in ("1", "true", "yes", "on", "0", "false", "no", "off"):
            raise UsageError(f"{args.key} is on or off, not {args.value!r}.", "Use true or false.")
        new = word in ("1", "true", "yes", "on")
    else:
        try:
            new = type(old)(args.value)
        except ValueError:
            raise UsageError(f"{args.key} needs a {type(old).__name__}, not {args.value!r}.",
                             f"For example: brutal-scholar config set {args.key} {old!r}") from None
    d[args.key] = new
    save_config(paths, Config.from_dict(d))
    return {"set": {args.key: new}}


def _clean_id(value: str, prefixes: tuple) -> str:
    v = value.strip()
    for prefix in prefixes:
        if v.lower().startswith(prefix):
            v = v[len(prefix):]
    return v.strip().strip("/")


def _set_author(args, paths, cfg) -> dict:
    from ..config import save_config
    from ..errors import UsageError
    if not args.name and args.orcid is None and args.openalex is None and args.dblp is None:
        raise UsageError("Nothing to set.", 'Pass --name "Your Name" (repeat it for each spelling), --orcid, '
                                            "--openalex or --dblp.")
    author = cfg.author
    if args.name:
        names = _merge([], [" ".join(n.split()) for n in args.name if n.strip()])
        if not names:
            raise UsageError("The name is empty.", 'Pass --name "Your Name".')
        author.names = names
    if args.orcid is not None:
        orcid = _clean_id(args.orcid, ("https://orcid.org/", "http://orcid.org/", "orcid.org/", "orcid:")).upper()
        if orcid and not _ORCID.match(orcid):
            raise UsageError(f"{args.orcid!r} is not an ORCID iD.", "It looks like 0000-0002-1825-0097.")
        author.orcid = orcid or None
    if args.openalex is not None:
        oa = _clean_id(args.openalex, ("https://openalex.org/authors/", "https://openalex.org/",
                                       "openalex.org/authors/", "openalex.org/"))
        oa = oa[:1].upper() + oa[1:]
        if oa and not _OPENALEX_AUTHOR.match(oa):
            raise UsageError(f"{args.openalex!r} is not an OpenAlex author ID.", "It looks like A5023888391.")
        author.openalex = oa or None
    if args.dblp is not None:
        dblp = _clean_id(args.dblp, ("https://dblp.org/pid/", "https://dblp.uni-trier.de/pid/", "dblp.org/pid/"))
        if dblp.endswith(".html"):
            dblp = dblp[: -len(".html")]
        author.dblp = dblp or None
    save_config(paths, cfg)
    return {"author": cfg.to_dict()["author"]}


def _add_folder(args, paths, cfg) -> dict:
    from ..config import save_config
    from ..errors import UsageError
    folder = Path(args.path).expanduser()
    if not folder.is_dir():
        raise UsageError(f"Not a folder: {args.path}", "Check the path.")
    resolved, root = folder.resolve(), paths.root.resolve()
    if resolved == root or root in resolved.parents:
        raise UsageError("That folder is the data folder, or inside it.",
                         "Add the folders where your own PDFs live. The data folder is never scanned.")
    before = len(cfg.paper_folders)
    cfg.paper_folders = _merge_paths(cfg.paper_folders, [_norm(folder)])
    save_config(paths, cfg)
    return {"paper_folders": cfg.paper_folders, "added": len(cfg.paper_folders) > before}


def _add_bib(args, paths, cfg) -> dict:
    from ..config import save_config
    from ..errors import UsageError
    bib = Path(args.path).expanduser()
    if not bib.is_file():
        raise UsageError(f"Not a file: {args.path}", "Check the path.")
    if not bib.name.lower().endswith((".bib", ".bib.gz")):
        raise UsageError(f"{bib.name} is not a BibTeX file.", "Pass a .bib or .bib.gz file.")
    before = len(cfg.bib_files)
    cfg.bib_files = _merge_paths(cfg.bib_files, [_norm(bib)])
    save_config(paths, cfg)
    return {"bib_files": cfg.bib_files, "added": len(cfg.bib_files) > before}


def _yes_no(flag: str, value: str):
    from ..errors import UsageError
    word = value.strip().lower()
    if word in _NONE:
        return None
    if word in ("1", "true", "yes", "on"):
        return True
    if word in ("0", "false", "no"):
        return False
    raise UsageError(f"{flag} is yes or no, not {value!r}.", f"For example: {flag} yes")


def _number(flag: str, value: str, whole: bool):
    from ..errors import UsageError
    word = value.strip().lower()
    if word in _NONE:
        return None
    try:
        n = int(word) if whole else float(word)
    except ValueError:
        n = -1
    if n < 0:
        kind = "a whole number of days" if whole else "an amount in US dollars"
        raise UsageError(f"{flag} needs {kind} (or none), not {value!r}.", f"For example: {flag} 120")
    return int(n) if whole or float(n).is_integer() else n


def _rank(flag: str, value: str, allowed: tuple):
    from ..errors import UsageError
    word = value.strip().upper()
    if word.lower() in _NONE:
        return None
    if word not in allowed:
        raise UsageError(f"{flag} is one of {', '.join(allowed)} (or none), not {value!r}.",
                         f"For example: {flag} {allowed[1] if len(allowed) > 1 else allowed[0]}")
    return word


def _set_venue_constraints(args, paths, cfg) -> dict:
    """Merge the given filters into Config.venue_constraints. `none` removes one; nothing else changes."""
    from ..config import save_config
    from ..errors import UsageError
    given = {
        "within_days": (args.within_days, lambda v: _number("--within-days", v, whole=True)),
        "rank_floor": (args.rank_floor, lambda v: _rank("--rank-floor", v, RANKS)),
        "ccf_floor": (args.ccf_floor, lambda v: _rank("--ccf-floor", v, CCF_RANKS)),
        "virtual_required": (args.virtual_required, lambda v: _yes_no("--virtual-required", v)),
        "open_access": (args.open_access, lambda v: _yes_no("--open-access", v)),
        "max_fee_usd": (args.max_fee_usd, lambda v: _number("--max-fee-usd", v, whole=False)),
    }
    if not args.clear and all(raw is None for raw, _ in given.values()):
        raise UsageError("Nothing to set.", "Pass at least one filter, for example --within-days 120 --rank-floor A, "
                                            "or --clear to remove them all.")
    current = {} if args.clear else dict(cfg.venue_constraints or {})
    changed = {}
    for key, (raw, parse) in given.items():
        if raw is None:
            continue
        value = parse(raw)
        if value is None or value is False:
            current.pop(key, None)            # off is the same as no filter
        else:
            current[key] = value
        changed[key] = value
    cfg.venue_constraints = current
    save_config(paths, cfg)
    return {"venue_constraints": current, "changed": changed, "cleared": bool(args.clear)}


def run(args, ctx):
    from ..config import load_config
    if args.action == "init":
        return _init(args, ctx)
    paths = ctx.paths()
    cfg = load_config(paths)
    if args.action == "show":
        return {"data_dir": str(paths.root).replace("\\", "/"), "config": cfg.to_dict()}
    if args.action == "set":
        return _set(args, paths, cfg)
    if args.action == "set-author":
        return _set_author(args, paths, cfg)
    if args.action == "add-folder":
        return _add_folder(args, paths, cfg)
    if args.action == "set-venue-constraints":
        return _set_venue_constraints(args, paths, cfg)
    return _add_bib(args, paths, cfg)
