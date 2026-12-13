"""The demo data folder. WORKSTREAM G owns this file.

`install(root, source=...)` builds a data folder a stranger can try every path on,
from the plugin's `demo/` folder (`source`):

* a config written by the same code as `config init` (the paper folder is
  `<root>/papers-demo`; the researcher is the fictional name in the manifest, so every
  paper is a reference except the draft);
* the records in `demo/records/`, rendered with dates relative to the install day:
  two projects, their experiments, a team and its people, a venue watch list;
* the two seeds in `demo/seeds/`, as inbox files captured by the phone shortcut;
* unless `fetch=False`: each paper in `manifest.json`, fetched from arXiv through the
  transport (HttpTransport keeps arXiv's 3 s pace), ingested offline (the IDs are
  known) with the manifest's record filled in before each entry is stored (so the
  folder is named from arXiv's title, authors and year, not from page 1), and indexed.

It is safe to run again. The install day is kept in `state/demo.json`, nothing that
exists is overwritten, and a PDF already there is not fetched again. A folder that
is not empty and holds no `state/demo.json` is refused. The pointer to the
researcher's own data folder is changed only when the caller asks (`switch_pointer`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable

from .errors import UsageError
from .fsutil import read_json, read_text, remove, write_json_atomic

PAPERS_DIR = "papers-demo"
STATE_FILE = "demo.json"                 # under state/: marks the folder as a demo and keeps the install day
ALLOWED_LICENCES = ("http://creativecommons.org/licenses/by/4.0/",
                    "http://creativecommons.org/licenses/by-sa/4.0/",
                    "http://creativecommons.org/publicdomain/zero/1.0/")
PDF_URL = re.compile(r"^https://arxiv\.org/pdf/\d{4}\.\d{4,5}v\d+$")
FILE_NAME = re.compile(r"^(?:[a-z0-9][a-z0-9._-]{0,30}/)?[a-z0-9][a-z0-9._-]{0,40}\.pdf$", re.I)
PROVENANCE = "demo-manifest"
SEED_VIA = "shortcut"
_TOKEN = re.compile(r"\{\{(root|date|year|time)(?::([+-]\d+)(?:T(\d\d):(\d\d):(\d\d))?)?\}\}")
_DEFAULT_CLOCK = time(9, 0, 0)


# --------------------------------------------------------------------------- where the demo comes from


def find_source(explicit: str | None = None) -> Path:
    """The plugin's `demo/` folder: `explicit`, else `$CLAUDE_PLUGIN_ROOT/demo`, else the source checkout's.

    The installed command is a wheel of the Python package only, so the skill passes
    `--source "${CLAUDE_PLUGIN_ROOT}/demo"`. CLAUDE_PLUGIN_ROOT is a folder path, not a secret.
    """
    fix = 'Pass the plugin\'s demo folder: --source "${CLAUDE_PLUGIN_ROOT}/demo".'
    if explicit:
        folder = Path(explicit).expanduser()
        if (folder / "manifest.json").is_file():
            return folder
        raise UsageError(f"{explicit} holds no manifest.json.", fix, code="DEMO_SOURCE_MISSING")
    candidates = []
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if plugin_root:
        candidates.append(Path(plugin_root) / "demo")
    candidates.append(Path(__file__).resolve().parents[3] / "demo")   # python/src/brutal_scholar -> plugin root
    for folder in candidates:
        if (folder / "manifest.json").is_file():
            return folder
    raise UsageError("The demo's manifest was not found.", fix, code="DEMO_SOURCE_MISSING")


def load_manifest(source: Path) -> dict:
    """The manifest, checked: allowed licences, one draft, safe file names, pinned arXiv PDF links."""
    try:
        manifest = json.loads(read_text(Path(source) / "manifest.json"))
    except (OSError, ValueError) as exc:
        raise UsageError(f"The demo manifest cannot be read: {type(exc).__name__}.",
                         "Reinstall the plugin.", code="DEMO_MANIFEST_BAD") from None
    papers = manifest.get("papers") if isinstance(manifest, dict) else None
    problems = []
    if not isinstance(papers, list) or not papers:
        problems.append("no papers")
        papers = []
    files = set()
    for p in papers:
        name = p.get("arxiv", "?") if isinstance(p, dict) else "?"
        if not isinstance(p, dict):
            problems.append("a paper that is not an object")
            continue
        if p.get("licence") not in ALLOWED_LICENCES:
            problems.append(f"{name}: licence {p.get('licence')!r} is not CC BY 4.0, CC BY-SA 4.0 or CC0")
        if not PDF_URL.match(str(p.get("pdf", ""))) or not str(p.get("pdf", "")).endswith(
                f"{p.get('arxiv')}{p.get('version')}"):
            problems.append(f"{name}: the PDF link is not a pinned arXiv version")
        file = str(p.get("file", ""))
        if not FILE_NAME.match(file) or ".." in file or file.casefold() in files:
            problems.append(f"{name}: bad or repeated file name {file!r}")
        files.add(file.casefold())
        if p.get("role") not in ("reference", "draft"):
            problems.append(f"{name}: role must be reference or draft")
    if sum(1 for p in papers if isinstance(p, dict) and p.get("role") == "draft") != 1:
        problems.append("there must be exactly one draft")
    if problems:
        raise UsageError("The demo manifest is not valid: " + "; ".join(problems[:5]) + ".",
                         "Reinstall the plugin.", code="DEMO_MANIFEST_BAD")
    return manifest


# --------------------------------------------------------------------------- templates


def venue_year(day: date) -> int:
    """The edition whose paper deadline falls on `day`: a deadline from September on is next year's."""
    return day.year + (1 if day.month >= 9 else 0)


def render(text: str, root: Path, day: date) -> str:
    """Fill the tokens: {{root}}, {{date:+N}}, {{year:+N}}, {{time:-N}} and {{time:-NTHH:MM:SS}} (UTC)."""
    root_s = str(root).replace("\\", "/")

    def one(m: re.Match) -> str:
        kind, offset = m.group(1), int(m.group(2) or 0)
        when = day + timedelta(days=offset)
        if kind == "root":
            return root_s
        if kind == "date":
            return when.isoformat()
        if kind == "year":
            return str(venue_year(when))
        clock = time(int(m.group(3)), int(m.group(4)), int(m.group(5))) if m.group(3) else _DEFAULT_CLOCK
        return datetime.combine(when, clock, tzinfo=timezone.utc).isoformat()

    return _TOKEN.sub(one, text)


def _plain(value):
    """Dates YAML may have read as date objects, back to ISO strings (records keep dates as text)."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _write_record_text(target: Path, text: str) -> None:
    from .records import split_front_matter, write_record
    meta, body = split_front_matter(text)
    write_record(target, _plain(meta), body)


def seed_file_name(captured: str, key: str) -> str:
    """`YYYYMMDD-HHMMSS-<4 hex>.md`, from the capture time; the hex is fixed per seed."""
    when = datetime.fromisoformat(captured)
    return f"{when:%Y%m%d-%H%M%S}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:4]}.md"


# --------------------------------------------------------------------------- the folder


def _check_folder(root: Path) -> bool:
    """True when `root` is already a demo (a rerun). Refuses a folder that is neither empty nor a demo."""
    if not root.exists():
        return False
    if not root.is_dir():
        raise UsageError(f"{root} is a file, not a folder.", "Give a new folder for the demo, e.g. ~/brutal-scholar-demo.")
    if (root / "state" / STATE_FILE).is_file():
        return True
    if any(root.iterdir()):
        raise UsageError(f"{root} is not empty and is not a demo folder.",
                         "Give a new or empty folder for the demo, e.g. ~/brutal-scholar-demo. "
                         "Your own data folder is never used for the demo.", code="DEMO_FOLDER_NOT_EMPTY")
    return False


class _Ctx:
    """What `config init` needs from the command's context."""

    def __init__(self, warn: Callable[[str], None]):
        self.warn = warn


def _configure(root: Path, manifest: dict, *, first: bool, switch_pointer: bool,
               warn: Callable[[str], None]) -> dict:
    """The config, through the same functions as `config init`, `config set-author` and `config set`."""
    from .cli import config as config_cli
    from .config import load_config
    from .paths import DataPaths
    ctx = _Ctx(warn)
    out = config_cli._init(argparse.Namespace(data_dir=str(root), paper_folder=[str(root / PAPERS_DIR)], bib=[],
                                              git=False, no_pointer=not switch_pointer), ctx)
    if first:
        paths = DataPaths(root)
        researcher = (manifest.get("researcher") or {}).get("name") or "Riley Example"
        config_cli._set_author(argparse.Namespace(name=[researcher], orcid=None, openalex=None, dblp=None),
                               paths, load_config(paths))
        for key, value in (("field_of_study", "natural language processing"), ("capture_channel", SEED_VIA)):
            config_cli._set(argparse.Namespace(key=key, value=value), paths, load_config(paths))
    return out


def _records(source: Path, root: Path, day: date) -> dict:
    """Render demo/records/ into the data folder. A file already there is kept as it is."""
    counts = {"projects": 0, "experiments": 0, "teams": 0, "people": 0, "watch_list": 0}
    written, kept = [], []
    base = Path(source) / "records"
    for template in sorted(p for p in base.rglob("*") if p.is_file()):
        rel = template.relative_to(base).as_posix()
        target = root / rel
        kind = {"projects": "projects", "experiments": "experiments", "venues": "watch_list"}.get(rel.split("/")[0])
        if rel.startswith("collab/"):
            kind = rel.split("/")[1]
        if kind in counts:
            counts[kind] += 1
        if target.exists():
            kept.append(rel)
            continue
        text = render(read_text(template), root, day)
        if template.suffix == ".json":
            write_json_atomic(target, json.loads(text))
        else:
            _write_record_text(target, text)
        written.append(rel)
    try:                                         # the watch list counts its venues, not its file
        counts["watch_list"] = len((read_json(root / "venues" / "watch.json", default=None) or {}).get("venues") or [])
    except (OSError, ValueError, AttributeError):
        pass
    return {"counts": counts, "written": written, "kept": kept}


def _seeds(source: Path, root: Path, day: date, state: dict) -> dict:
    """The seeds as inbox files. A seed already placed (even if taken in since) is not placed again."""
    from .records import split_front_matter
    placed = state.setdefault("seeds", {})
    written, kept = [], []
    for template in sorted((Path(source) / "seeds").glob("*.md")):
        key = template.stem
        if key in placed:
            kept.append(placed[key])
            continue
        text = render(read_text(template), root, day)
        meta, _ = split_front_matter(text)
        rel = f"inbox/{seed_file_name(str(_plain(meta['captured'])), key)}"
        if not (root / rel).exists():
            _write_record_text(root / rel, text)
        placed[key] = rel
        written.append(rel)
    return {"written": written, "kept": kept, "files": [placed[k] for k in sorted(placed)]}


# --------------------------------------------------------------------------- the papers


def make_transport(paths, config):
    """The real transport. Tests replace this function."""
    from .http import HttpTransport
    return HttpTransport(paths, config=config)


def _is_pdf(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _fetch_papers(manifest: dict, folder: Path, transport, say: Callable[[str], None]) -> dict:
    from .http import classify
    papers = manifest["papers"]
    fetched, there, failed = [], [], []
    todo = [p for p in papers if not _is_pdf(folder / p["file"])]
    there = [p["arxiv"] for p in papers if p not in todo]
    if todo:
        say(f"demo: fetching {len(todo)} open-access paper{'s' if len(todo) != 1 else ''} from arXiv, "
            f"one every 3 seconds (about {max(1, round(len(todo) * 3.2 / 60))} min)")
    for n, p in enumerate(todo, 1):
        label = f"{p['arxiv']}{p['version']}"
        say(f"demo: {n} of {len(todo)}: {label}")
        try:
            response = transport.get(p["pdf"], accept="application/pdf", purpose="demo: open-access paper")
        except Exception as exc:                      # one paper must not stop the others
            failed.append({"arxiv": label, "reason": f"{type(exc).__name__}"})
            continue
        if response.status == 200 and response.body[:5] == b"%PDF-":
            _write_bytes_atomic(folder / p["file"], response.body)
            fetched.append(label)
        else:
            outcome, reason = classify(response, "application/pdf")
            failed.append({"arxiv": label, "reason": reason or (f"{outcome}, HTTP {response.status}"
                                                                if response.status else outcome)})
        cache_file = getattr(transport, "_cache_file", None)     # a PDF need not sit in the HTTP cache too
        if callable(cache_file):
            try:
                remove(cache_file(p["pdf"], "application/pdf"))
            except OSError:
                pass
    return {"fetched": fetched, "already_there": there, "failed": failed}


def _entries_by_file(store, folder: Path, manifest: dict) -> dict:
    """manifest file name -> the entry holding that file."""
    from .journal import norm_path
    wanted = {norm_path(str(folder / p["file"])): p["file"] for p in manifest["papers"]}
    found = {}
    for entry in store.iter_entries():
        for f in entry.files:
            name = wanted.get(norm_path(f.path))
            if name and not f.missing:
                found[name] = entry
    return found


def _manifest_record(entry, paper: dict) -> None:
    """The manifest's metadata (arXiv's record) on an entry, with its provenance. Nothing is written."""
    from .model import Author, OpenAccess
    entry.title, entry.title_source = paper["title"], "arxiv"
    entry.authors = [Author(name=n) for n in paper["authors"]]
    entry.year = int(paper["year"])
    entry.ids.arxiv = paper["arxiv"]             # the manifest names the file's own work; page 1 may cite another
    entry.oa = OpenAccess(is_oa=True, license=paper["licence"], url=paper["abs"])
    for key in ("title", "authors", "year", "ids.arxiv", "oa"):
        entry.provenance[key] = PROVENANCE


def _manifest_prefill(folder: Path, papers: list[dict]) -> Callable:
    """ingest's `prefill`: a demo paper's new entry gets the manifest's record before it is stored,
    so its folder is named from arXiv's title, authors and year, not from page 1 (a folder name never
    changes once made)."""
    from .journal import abs_path, norm_path
    by_path = {norm_path(abs_path(folder / p["file"])): p for p in papers}

    def prefill(entry, path: str) -> None:
        paper = by_path.get(norm_path(path))
        if paper is not None:
            _manifest_record(entry, paper)
    return prefill


def _fill_in(store, entry, paper: dict) -> bool:
    """Metadata from the manifest (arXiv's record), and the draft's kind. True when the entry changed."""
    before = entry.to_front_matter()
    _manifest_record(entry, paper)
    if paper["role"] == "draft":
        entry.kind, entry.kind_confirmed = "draft", True
        entry.provenance["kind"] = PROVENANCE
    if entry.to_front_matter() == before:
        return False
    store.update(entry)
    return True


def _library(paths, config, manifest: dict, folder: Path, *, anything_new: bool,
             say: Callable[[str], None], warn: Callable[[str], None]) -> dict:
    """Ingest papers-demo (offline), settle any demo file left in the quarantine, fill in, index.

    Every demo file is a paper, so it is named in `treat_as_paper` by its path, the rule a
    researcher's "paper" answer leaves: the scanner's guess cannot skip it. (A real paper
    whose page 1 says "resume training" reads as personal to the scanner.)
    """
    from . import ingest as ingest_mod
    from . import rules as rules_mod
    from .journal import abs_path, norm_path, read_jsonl_tolerant
    from .store import Store
    present = [p for p in manifest["papers"] if _is_pdf(folder / p["file"])]
    out: dict = {"ingest": None, "quarantine_answered": 0, "taken_off_skip_list": 0, "filled_in": 0, "index": None}
    if not present:
        return out
    rules = rules_mod.load_rules(paths)
    added = [rules_mod.add_rule(rules, "treat_as_paper", abs_path(folder / p["file"])) for p in present]
    if any(added):
        rules_mod.save_rules(paths, rules)
    demo_files = {norm_path(abs_path(folder / p["file"])) for p in present}
    skipped = [r["path"] for r in read_jsonl_tolerant(paths.skip_list)[0]
               if r.get("path") and norm_path(r["path"]) in demo_files]
    if skipped:                                  # skipped by an earlier run: look at them again
        out["taken_off_skip_list"] = len(ingest_mod.forget_skipped(paths, skipped, config=config)["forgotten"])
    by_file = _entries_by_file(Store(paths), folder, manifest)
    if anything_new or any(p["file"] not in by_file for p in present):
        prefill = _manifest_prefill(folder, present)
        report = ingest_mod.ingest(paths, [folder], offline=True, config=config, progress=say, sync_index=False,
                                   prefill=prefill)
        for note in report.pop("notes", []):
            warn(note)
        out["ingest"] = report
        stuck = [it["path"] for it in ingest_mod.list_quarantine(paths).get("items", [])
                 if norm_path(it.get("path", "")) in demo_files]
        if stuck:            # the demo's own papers: the answer is known
            done = ingest_mod.answer_quarantine(paths, stuck, as_kind="paper", remember="file", offline=True,
                                                config=config, progress=say, sync_index=False, prefill=prefill)
            out["quarantine_answered"] = done.get("answered", 0)
    store = Store(paths)
    by_file = _entries_by_file(store, folder, manifest)
    papers = {p["file"]: p for p in present}
    out["filled_in"] = sum(_fill_in(store, entry, papers[name]) for name, entry in sorted(by_file.items()))
    missing = sorted(p["arxiv"] for p in present if p["file"] not in by_file)
    if missing:
        warn(f"{len(missing)} demo paper(s) did not become library entries: {', '.join(missing)}. "
             "Run `brutal-scholar quarantine list` to see why.")
    if out["ingest"] is not None or out["filled_in"]:
        say("demo: building the search index")
        out["index"], warnings = ingest_mod.sync_index(paths, Store(paths), say)
        for w in warnings:
            warn(w)
    return out


# --------------------------------------------------------------------------- the install


def install(root: Path, *, source: Path, fetch: bool = True, switch_pointer: bool = False, transport=None,
            progress: Callable[[str], None] | None = None, warn: Callable[[str], None] | None = None,
            today: date | None = None) -> dict:
    """Build (or complete) the demo data folder at `root`. Returns counts and the next steps."""
    from .cli.config import _refuse_bad_location
    from .config import load_config
    from .model import now_iso
    from .paths import DataPaths, pointer_file
    from .store import Store
    say = progress or (lambda _m: None)
    warn = warn or (lambda _m: None)
    root = Path(root).expanduser().resolve()
    manifest = load_manifest(source)
    _refuse_bad_location(root)
    rerun = _check_folder(root)
    state_path = root / "state" / STATE_FILE
    try:
        state = (read_json(state_path, default=None) or {}) if rerun else {}
    except (OSError, ValueError):                # damaged: the files on disk still say what is there
        state = {}
    if not isinstance(state, dict):
        state = {}
    saved = json.dumps(state, sort_keys=True)
    if not state.get("day"):
        state.update(schema=1, day=(today or date.today()).isoformat(), installed=now_iso(),
                     manifest=manifest.get("name", "brutal-scholar demo"))
    day = date.fromisoformat(state["day"])
    (root / PAPERS_DIR).mkdir(parents=True, exist_ok=True)
    write_json_atomic(state_path, state)         # the folder is a demo from here on, so a rerun may finish it

    config_out = _configure(root, manifest, first=not state.get("configured"), switch_pointer=switch_pointer,
                            warn=warn)
    state["configured"] = True
    records = _records(Path(source), root, day)
    seeds = _seeds(Path(source), root, day, state)
    if json.dumps(state, sort_keys=True) != saved:
        write_json_atomic(state_path, state)

    paths = DataPaths(root)
    config = load_config(paths)
    folder = root / PAPERS_DIR
    papers: dict = {"in_manifest": len(manifest["papers"])}
    library: dict = {}
    if fetch:
        needed = [p for p in manifest["papers"] if not _is_pdf(folder / p["file"])]
        if needed and transport is None:
            transport = make_transport(paths, config)
        got = _fetch_papers(manifest, folder, transport, say) if needed else \
            {"fetched": [], "already_there": [p["arxiv"] for p in manifest["papers"]], "failed": []}
        papers.update({"fetched": len(got["fetched"]), "already_there": len(got["already_there"]),
                       "failed": got["failed"]})
        if got["failed"]:
            warn(f"{len(got['failed'])} paper(s) could not be fetched; run the same install again later to "
                 "fetch the rest (what is there is kept).")
        library = _library(paths, config, manifest, folder, anything_new=bool(got["fetched"]), say=say, warn=warn)
    else:
        papers["skipped"] = "--no-fetch: run the same install again without --no-fetch to fetch and ingest them"

    store = Store(paths)
    by_file = _entries_by_file(store, folder, manifest)
    draft = next(p for p in manifest["papers"] if p["role"] == "draft")
    draft_entry = by_file.get(draft["file"])
    library.update(entries=len(by_file), references=sum(1 for e in by_file.values() if e.kind == "reference"),
                   drafts=sum(1 for e in by_file.values() if e.kind == "draft"))
    draft_path = str(folder / draft["file"]).replace("\\", "/")
    library["draft"] = {"path": draft_path, "id": draft_entry.id if draft_entry else None,
                        "kind": draft_entry.kind if draft_entry else None, "arxiv": draft["arxiv"],
                        "note": draft.get("note", "")}

    try:
        pointer = (read_json(pointer_file(), default=None) or {}).get("data_dir")
    except (OSError, ValueError, AttributeError):
        pointer = None
    root_s = str(root).replace("\\", "/")
    points_here = bool(pointer) and os.path.normcase(os.path.abspath(pointer)) == os.path.normcase(root_s)
    venue = next(iter(_project_venues(root, "rag-faithfulness")), None)
    return {
        "data_dir": root_s,
        "rerun": rerun,
        "install_day": state["day"],
        "config": {"paper_folders": config.paper_folders, "author": config.author.names},
        "records": {**records["counts"], "inbox": len(seeds["files"]),
                    "written": len(records["written"]) + len(seeds["written"]),
                    "kept": len(records["kept"]) + len(seeds["kept"])},
        "seeds": seeds["files"],
        "papers": papers,
        "library": library,
        "pointer": {"changed": bool(switch_pointer), "data_dir": pointer, "points_at_demo": points_here,
                    "previous": config_out.get("previous_data_dir")},
        "next_steps": next_steps(root_s, draft_path, venue, seeds["files"], points_here, fetched=fetch),
    }


def _project_venues(root: Path, slug: str) -> list[dict]:
    from .records import read_record
    try:
        meta, _ = read_record(root / "projects" / slug / "project.md")
    except Exception:                    # a project the researcher broke or removed: no venue to name
        return []
    return [v for v in (meta.get("venues") or []) if isinstance(v, dict)]


def next_steps(root: str, draft: str, venue: dict | None, seeds: list[str], points_here: bool,
               fetched: bool = True) -> list[str]:
    at = f" for {venue.get('key')} {venue.get('year')}" if venue else ""
    steps = []
    if not fetched:
        steps.append(f'Fetch and ingest the papers: run `brutal-scholar demo install "{root}"` again, '
                     "without --no-fetch.")
    if points_here:
        steps.append("brutal-scholar now uses the demo folder. Switch back with "
                     "`brutal-scholar config init --data-dir <your folder>`.")
    else:
        steps.append(f'Your configured data folder is still in use. Work in the demo with `--data-dir "{root}"` on '
                     f'each command, or switch with `brutal-scholar config init --data-dir "{root}"` and back with '
                     "`brutal-scholar config init --data-dir <your folder>`. `brutal-scholar config show` names "
                     "the folder in use.")
    steps += [f"Review the draft{at}: run the brutal-scholar:brutal-paper-review skill on {draft}.",
              "Turn a seed into an idea brief: run the brutal-scholar:idea-pipeline skill on "
              + (f"inbox/{Path(seeds[0]).name}" if seeds else "a seed in inbox/") + " (quick mode first).",
              "See the research board: run the brutal-scholar:board skill."]
    return steps
