"""The retrieval acceptance run, on the researcher's own papers. Not shipped with the plugin.

    python evals/retrieval/run_private.py [--skip-ingest] [--threads N]

It reads `evals/retrieval/local.json` (git-ignored):

    {"roots": ["<folder of PDFs>", ...],
     "bib_files": ["<.bib or .bib.gz>", ...],
     "data_dir": "<scratch data folder OUTSIDE this repo>"}

and prints "skipped: no local.json" (exit 0) when that file is absent.

What it does:
  1. runs the product's own `brutal-scholar ingest --offline` through the command
     line into the scratch data folder, with the real embedding model;
  2. gate 1, coverage: every query's target maps to an entry (a miss is listed
     with its target key);
  3. gate 2, retrieval: the 40 bake-off queries through `Index.search`; passes
     when recall@5 is at least 0.95.

Exit codes: 0 passed or skipped, 1 a gate failed, 2 the run could not start.
Nothing here reads a key, and no source is contacted (`--offline`).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SRC = REPO / "plugins" / "brutal-scholar" / "python" / "src"

# bakeoff.md, "bge-small-en-v1.5, ta+intro": 363 papers, 40 queries.
BASELINE = {"R@1": 0.825, "R@5": 1.0, "R@10": 1.0, "MRR": 0.906}
BAKEOFF_PAPERS = 363
PASS_R5 = 0.95
# The bake-off's rank of each query's target with that recipe (results/retrieval-1.json, "bge-small/ta+intro").
BAKEOFF_RANKS = {"t03": 2, "t05": 2, "t06": 2, "t07": 2, "t08": 4, "t10": 2, "t30": 2}      # every other query: 1
COLS = ("R@1", "R@5", "R@10", "MRR")


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _child_env(fake_embedder: bool, threads: int | None) -> dict:
    """The environment for the command: this repo's code, no key-like variables, the real embedder."""
    from brutal_scholar.hygiene import key_like_names
    drop = set(key_like_names())                      # names only; values are never read
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONUTF8"] = "1"
    if fake_embedder:
        env["BRUTAL_SCHOLAR_EMBEDDER"] = "fake"
    else:
        env.pop("BRUTAL_SCHOLAR_EMBEDDER", None)
    if threads:
        env["BRUTAL_SCHOLAR_EMBED_THREADS"] = str(threads)
    return env


def _cli(argv: list[str], env: dict) -> tuple[int, dict]:
    """Run `brutal-scholar --json ...` in a child process; progress stays on this terminal's stderr."""
    cmd = [sys.executable, "-c", "import sys; from brutal_scholar.cli import main; sys.exit(main())", "--json", *argv]
    proc = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError:
        payload = {"ok": False, "error": {"code": "BAD_OUTPUT", "message": (lines[-1] if lines else "")[:300]}}
    return proc.returncode, payload


def _fmt(m: dict) -> str:
    return "  ".join(f"{m[c]:.3f}" for c in COLS)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Retrieval acceptance on the researcher's own papers.")
    ap.add_argument("--config", default=str(HERE / "local.json"), help="the local config (default: local.json here)")
    ap.add_argument("--queries", default=str(HERE / "queries.json"))
    ap.add_argument("--out", default=str(HERE / "out"), help="where the run summary goes (git-ignored)")
    ap.add_argument("--skip-ingest", action="store_true", help="reuse the scratch data folder as it is")
    ap.add_argument("--threads", type=int, help="threads for the embedding model")
    ap.add_argument("-k", type=int, default=100, help="how deep to look for each target (1 to 100)")
    ap.add_argument("--fake-embedder", action="store_true", help="for this script's own tests; never an acceptance run")
    a = ap.parse_args(argv)

    config = Path(a.config)
    if not config.is_file():
        print("skipped: no local.json")
        return 0
    cfg = json.loads(config.read_text(encoding="utf-8"))
    roots = [Path(r).expanduser() for r in cfg.get("roots", [])]
    bibs = [Path(b).expanduser() for b in cfg.get("bib_files", [])]
    if not cfg.get("data_dir"):
        print('cannot start: local.json needs "data_dir", a scratch folder outside this repo')
        return 2
    data_dir = Path(cfg["data_dir"]).expanduser().resolve()
    if _inside(data_dir, REPO):
        print(f"cannot start: data_dir must be outside the repo ({REPO})")
        return 2
    missing = [str(p) for p in roots if not p.is_dir()] + [str(p) for p in bibs if not p.is_file()]
    if missing and not a.skip_ingest:
        print("cannot start: not found: " + ", ".join(missing))
        return 2
    if not roots and not a.skip_ingest:
        print('cannot start: local.json needs "roots", the folders of PDFs to ingest')
        return 2

    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    from brutal_scholar.hygiene import scrub
    scrub()                                           # this process is key-free too
    if a.fake_embedder:
        os.environ["BRUTAL_SCHOLAR_EMBEDDER"] = "fake"
    else:
        os.environ.pop("BRUTAL_SCHOLAR_EMBEDDER", None)
    if a.threads:
        os.environ["BRUTAL_SCHOLAR_EMBED_THREADS"] = str(a.threads)
    from brutal_scholar.embed import model_present
    if not a.fake_embedder and not model_present():
        print("cannot start: the embedding model is not on this machine; run `brutal-scholar models pull`")
        return 2

    queries = json.loads(Path(a.queries).read_text(encoding="utf-8"))
    t0 = time.time()
    ingest_report = None
    if not a.skip_ingest:
        env = _child_env(a.fake_embedder, a.threads)
        init = ["--data-dir", str(data_dir), "config", "init", "--no-pointer"]
        for b in bibs:
            init += ["--bib", str(b)]
        code, out = _cli(init, env)
        if code != 0:
            print(f"cannot start: config init failed: {out.get('error')}")
            return 2
        print(f"ingesting {len(roots)} folder(s) into {data_dir} (offline) ...", flush=True)
        code, out = _cli(["--data-dir", str(data_dir), "ingest", *map(str, roots), "--offline"], env)
        if code != 0:
            print(f"cannot start: ingest failed: {out.get('error')}")
            return 2
        ingest_report = out.get("data")
        print("ingest: " + json.dumps(ingest_report))

    from brutal_scholar.evalset import entry_id_keys, metrics, run_queries, uncovered
    from brutal_scholar.index import Index
    from brutal_scholar.paths import DataPaths
    from brutal_scholar.store import Store
    paths = DataPaths(data_dir)
    store = Store(paths)
    index = Index(paths, store)
    sync = index.sync(progress=lambda msg: print(msg, file=sys.stderr, flush=True))   # a no-op when ingest already synced
    entries = [e for e in store.iter_entries() if not e.merged_into]
    n_files = sum(len(e.files) for e in entries)
    id_map = {e.id: entry_id_keys(e) for e in entries}

    misses = uncovered(queries, id_map)
    ranks = run_queries(index, queries, id_map, k=a.k)
    overall = metrics(ranks)
    types = sorted({q.get("type", "") for q in queries})
    by_type = {t: metrics([r for r, q in zip(ranks, queries) if q.get("type", "") == t]) for t in types}
    low = [(q, r) for q, r in zip(queries, ranks) if r is None or r > 5]
    gate1, gate2 = not misses, overall["R@5"] >= PASS_R5

    # Bake-off numbers only mean something for the 40 bake-off queries and the real model.
    acceptance = Path(a.queries).resolve() == (HERE / "queries.json").resolve() and not a.fake_embedder
    embedder = index.status()["expected"]["embedder"]
    print()
    print(f"retrieval acceptance: {len(entries)} entries, {n_files} files, {sync.rows} index rows, "
          f"{len(queries)} queries (bake-off: {BAKEOFF_PAPERS} papers, 40 queries)")
    print(f"embedder: {embedder}")
    if not acceptance:
        print("NOTE: not an acceptance run (other queries or the fake embedder); the bake-off row is for reference only")
    print(f"gate 1, coverage: {'PASS' if gate1 else 'FAIL'}  "
          f"{len(queries) - len(misses)}/{len(queries)} query targets map to an entry")
    for m in misses:
        print(f"    {m['id']:<5} no entry for {', '.join(m['targets'])}")
    print(f"gate 2, recall@5 >= {PASS_R5}: {'PASS' if gate2 else 'FAIL'}")
    print(f"    {'':<16}" + "  ".join(f"{c:>5}" for c in COLS))
    print(f"    {'this run':<16}{_fmt(overall)}")
    print(f"    {'bake-off':<16}{_fmt(BASELINE)}")
    for t in types:
        print(f"    {(t or 'untyped') + ' (' + str(by_type[t]['n']) + ')':<16}{_fmt(by_type[t])}")
    if low:
        print("queries not in the top 5:")
        for q, r in low:
            where = f"rank {r}" if r is not None else f"not in the top {a.k}"
            was = f"bake-off rank {BAKEOFF_RANKS.get(q['id'], 1)}   " if acceptance else ""
            print(f"    {q['id']:<5} {where:<22} {was}{', '.join(q['targets'])}")
    else:
        print("every query has its target in the top 5")
    if acceptance:
        moved = [(q["id"], BAKEOFF_RANKS.get(q["id"], 1), r) for q, r in zip(queries, ranks)
                 if r != BAKEOFF_RANKS.get(q["id"], 1)]
        if moved:
            print("ranks that differ from the bake-off (query: then -> now): "
                  + ", ".join(f"{i}: {b} -> {r if r is not None else 'none'}" for i, b, r in moved))
        else:
            print("every rank equals the bake-off's")

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {"entries": len(entries), "files": n_files, "rows": sync.rows, "k": a.k, "metrics": overall,
               "by_type": by_type, "baseline": BASELINE, "gate_coverage": gate1, "gate_recall": gate2,
               "uncovered": misses, "ranks": {q["id"]: r for q, r in zip(queries, ranks)}, "ingest": ingest_report,
               "embedder": embedder, "acceptance": acceptance, "seconds": round(time.time() - t0, 1)}
    (out_dir / "last-run.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"\n{'PASS' if gate1 and gate2 else 'FAIL'}  (summary: {out_dir / 'last-run.json'})")
    return 0 if gate1 and gate2 else 1


if __name__ == "__main__":
    sys.exit(main())
