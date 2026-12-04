"""The retrieval eval harness: metrics, the bake-off's ID scheme, and the private runner's gates."""
import importlib.util
import json
from pathlib import Path

import pytest
from idxkit import LONG

from brutal_scholar.evalset import build_id_map, entry_id_keys, metrics, run_queries, uncovered
from brutal_scholar.model import Entry, FileRef, Ids

REPO = Path(__file__).resolve().parents[2]
EVAL_DIR = REPO / "evals" / "retrieval"

# The bake-off's own ranks for bge-small with the frozen recipe (results/retrieval-1.json, "bge-small/ta+intro")
BAKEOFF_TA_INTRO = [1, 1, 2, 1, 2, 2, 2, 4, 1, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
                    1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]
# ... and with title + abstract only ("bge-small/ta").
BAKEOFF_TA = [1, 1, 2, 1, 2, 2, 42, 4, 1, 20, 1, 1, 1, 2, 1, 1, 1, 1, 1, 1,
              1, 1, 1, 1, 1, 9, 1, 1, 1, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]


# ------------------------------------------------------------------ metrics
def test_metrics_on_a_known_rank_list():
    m = metrics([1, 1, 2, 5, 6, 10, 11, None])
    assert m == {"n": 8, "R@1": 0.25, "R@5": 0.5, "R@10": 0.75, "MRR": 0.382}
    # MRR by hand: (1 + 1 + 1/2 + 1/5 + 1/6 + 1/10 + 1/11 + 0) / 8 = 0.38220
    assert metrics([None, None]) == {"n": 2, "R@1": 0.0, "R@5": 0.0, "R@10": 0.0, "MRR": 0.0}
    assert metrics([3]) == {"n": 1, "R@1": 0.0, "R@5": 1.0, "R@10": 1.0, "MRR": 0.333}
    assert metrics([]) == {"n": 0, "R@1": 0.0, "R@5": 0.0, "R@10": 0.0, "MRR": 0.0}
    assert metrics(iter([1, 2])) == {"n": 2, "R@1": 0.5, "R@5": 1.0, "R@10": 1.0, "MRR": 0.75}


def test_metrics_reproduce_the_bake_off_table():
    assert metrics(BAKEOFF_TA_INTRO) == {"n": 40, "R@1": 0.825, "R@5": 1.0, "R@10": 1.0, "MRR": 0.906}
    assert metrics(BAKEOFF_TA) == {"n": 40, "R@1": 0.775, "R@5": 0.925, "R@10": 0.95, "MRR": 0.848}
    assert metrics(BAKEOFF_TA_INTRO[:30]) == {"n": 30, "R@1": 0.767, "R@5": 1.0, "R@10": 1.0, "MRR": 0.875}


# ------------------------------------------------------------------ the ID scheme
SHA = "823403a033ee7649" + "0" * 24


@pytest.mark.parametrize("entry, keys", [
    (Entry(), set()),
    (Entry(ids=Ids(arxiv="2009.03300")), {"arxiv:2009.03300"}),
    (Entry(ids=Ids(doi="10.1109/TVCG.2011.107")), {"doi:10.1109/tvcg.2011.107"}),
    (Entry(ids=Ids(doi="10.1/a", alt_dois=["10.2/B"])), {"doi:10.1/a", "doi:10.2/b"}),
    (Entry(ids=Ids(acl="2025.hcinlp-1.8")), {"acl:2025.hcinlp-1.8"}),
    (Entry(ids=Ids(openalex="W123", dblp="conf/x/y")), set()),
    (Entry(files=[FileRef(path="C:/papers/shimodaira.pdf", sha1=SHA)]), {"hash:823403a033ee7649"}),
    (Entry(files=[FileRef(path="C:/papers/2025.findings-emnlp.1196.pdf", sha1=SHA)]),
     {"hash:823403a033ee7649", "acl:2025.findings-emnlp.1196"}),
    (Entry(files=[FileRef(path="C:\\papers\\2025.ACL-long.12.PDF", sha1=SHA)]),
     {"hash:823403a033ee7649", "acl:2025.ACL-long.12", "acl:2025.acl-long.12"}),
    (Entry(files=[FileRef(path="/home/x/2009.03300v2.pdf", sha1=SHA)]), {"hash:823403a033ee7649"}),
    (Entry(files=[FileRef(path="/home/x/notes.2025.acl-long.12.txt.pdf", sha1=SHA)]), {"hash:823403a033ee7649"}),
    (Entry(ids=Ids(arxiv="2602.04770", doi="10.5555/x", acl="2025.acl-long.1"),
           files=[FileRef(path="a/2025.acl-long.1.pdf", sha1="a" * 40), FileRef(path="b/copy.pdf", sha1="b" * 40)]),
     {"arxiv:2602.04770", "doi:10.5555/x", "acl:2025.acl-long.1", "hash:" + "a" * 16, "hash:" + "b" * 16}),
])
def test_entry_id_keys(entry, keys):
    assert entry_id_keys(entry) == keys


def test_every_bake_off_target_is_a_key_this_scheme_can_produce():
    queries = json.loads((EVAL_DIR / "queries.json").read_text(encoding="utf-8"))
    assert len(queries) == 40 and len({q["id"] for q in queries}) == 40
    assert sum(q["type"] == "topical" for q in queries) == 30 and sum(q["type"] == "known-item" for q in queries) == 10
    for q in queries:
        assert q["query"].strip() and len(q["targets"]) >= 1
        for t in q["targets"]:
            kind, _, value = t.partition(":")
            assert kind in {"arxiv", "acl", "doi", "hash"} and value == value.lower() and value
            if kind == "hash":
                assert len(value) == 16


# ------------------------------------------------------------------ run_queries on a real (fake-embedder) index
@pytest.fixture
def scored(lib, three):
    extra = lib.add("Attention Is All You Need", abstract="transformers attention. " + LONG, ids=Ids(arxiv="1706.03762"))
    for entry, ids, files in (
            (three.zebra, Ids(acl="2025.hcinlp-1.8"), []),
            (three.quantum, Ids(doi="10.1109/tvcg.2011.107"), []),
            (three.bread, Ids(), [FileRef(path="C:/p/bread.pdf", sha1="823403a033ee7649" + "f" * 24)])):
        e = lib.store.get(entry.id)
        e.ids, e.files = ids, files
        lib.store.update(e)
    index = lib.index()
    index.sync()
    queries = [
        {"id": "q1", "type": "topical", "targets": ["acl:2025.hcinlp-1.8"], "query": "zebra herds savanna collars"},
        {"id": "q2", "type": "topical", "targets": ["doi:10.1109/tvcg.2011.107"], "query": "quantum qubits noise"},
        {"id": "q3", "type": "known-item", "targets": ["hash:823403a033ee7649"], "query": "sourdough yeast bacteria"},
        {"id": "q4", "type": "known-item", "targets": ["arxiv:1706.03762", "arxiv:0000.00000"],
         "query": "sourdough yeast bacteria attention transformers"},
        {"id": "q5", "type": "topical", "targets": ["arxiv:9999.99999"], "query": "zebra"},
    ]
    return dict(index=index, queries=queries, id_map=build_id_map(lib.store), three=three, extra=extra)


def test_run_queries_gives_the_rank_of_the_first_target(scored):
    ranks = run_queries(scored["index"], scored["queries"], scored["id_map"])
    assert ranks[:3] == [1, 1, 1]
    assert ranks[3] in (1, 2)                         # one of its two targets exists; the other key is unknown
    assert ranks[4] is None                           # its target is not in the library
    assert metrics(ranks)["R@5"] == 0.8
    # k limits how deep a target may be found
    assert run_queries(scored["index"], [scored["queries"][0] | {"query": "sourdough yeast bacteria"}],
                       scored["id_map"], k=1) == [None]


def test_uncovered_lists_the_queries_with_no_entry(scored):
    assert uncovered(scored["queries"], scored["id_map"]) == [{"id": "q5", "targets": ["arxiv:9999.99999"]}]
    assert uncovered(scored["queries"][:4], scored["id_map"]) == []
    assert len(uncovered(scored["queries"], {})) == 5


def test_build_id_map_skips_merged_entries(lib, scored):
    gone = lib.store.get(scored["extra"].id)
    gone.merged_into = scored["three"].zebra.id
    lib.store.update(gone)
    assert scored["extra"].id not in build_id_map(lib.store)
    assert scored["extra"].id in scored["id_map"]


# ------------------------------------------------------------------ evals/retrieval/run_private.py
@pytest.fixture
def runner():
    spec = importlib.util.spec_from_file_location("run_private", EVAL_DIR / "run_private.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_runner_is_skipped_without_a_local_config(runner, tmp_path, capsys):
    assert runner.main(["--config", str(tmp_path / "absent.json")]) == 0
    assert capsys.readouterr().out.strip() == "skipped: no local.json"


def test_the_local_config_is_ignored_by_git():
    # A developer's own local.json may exist (it names their paper folders); it must never be committed.
    ignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    assert "evals/retrieval/local.json" in ignore and "evals/retrieval/out/" in ignore


def test_the_runner_baseline_is_the_bake_off_table(runner):
    assert runner.BASELINE == {"R@1": 0.825, "R@5": 1.0, "R@10": 1.0, "MRR": 0.906} and runner.PASS_R5 == 0.95
    queries = json.loads((EVAL_DIR / "queries.json").read_text(encoding="utf-8"))
    then = [runner.BAKEOFF_RANKS.get(q["id"], 1) for q in queries]
    assert then == BAKEOFF_TA_INTRO and metrics(then) == {"n": 40, **runner.BASELINE}


def test_the_runner_refuses_a_data_folder_inside_the_repo(runner, tmp_path, capsys):
    cfg = tmp_path / "local.json"
    cfg.write_text(json.dumps({"roots": [str(tmp_path)], "bib_files": [], "data_dir": str(REPO / "evals" / "scratch")}))
    assert runner.main(["--config", str(cfg)]) == 2
    assert "outside the repo" in capsys.readouterr().out
    cfg.write_text(json.dumps({"roots": [str(tmp_path / "nowhere")], "bib_files": [], "data_dir": str(tmp_path / "d")}))
    assert runner.main(["--config", str(cfg), "--fake-embedder"]) == 2
    assert "not found" in capsys.readouterr().out
    cfg.write_text(json.dumps({"roots": [str(tmp_path)]}))
    assert runner.main(["--config", str(cfg)]) == 2


def test_the_runner_stops_when_the_real_model_is_missing(runner, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBEDDER", "fake")              # restored after the runner clears it
    cfg = tmp_path / "local.json"
    cfg.write_text(json.dumps({"roots": [str(tmp_path)], "bib_files": [], "data_dir": str(tmp_path / "d")}))
    assert runner.main(["--config", str(cfg)]) == 2                    # the app home is a temp folder: no model
    assert "models pull" in capsys.readouterr().out


def _run(runner, scored, lib, tmp_path, queries, *extra):
    cfg, qfile = tmp_path / "local.json", tmp_path / "queries.json"
    cfg.write_text(json.dumps({"roots": [], "bib_files": [], "data_dir": str(lib.data_dir)}))
    qfile.write_text(json.dumps(queries))
    return runner.main(["--config", str(cfg), "--queries", str(qfile), "--out", str(tmp_path / "out"),
                        "--skip-ingest", "--fake-embedder", *extra])


def test_the_runner_passes_both_gates(runner, scored, lib, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBEDDER", "fake")
    code = _run(runner, scored, lib, tmp_path, scored["queries"][:4])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "gate 1, coverage: PASS  4/4" in out and "gate 2, recall@5 >= 0.95: PASS" in out
    assert "4 entries, 1 files, 13 index rows, 4 queries" in out
    assert "bake-off        0.825  1.000  1.000  0.906" in out and "this run        " in out
    assert "every query has its target in the top 5" in out and "not an acceptance run" in out
    summary = json.loads((tmp_path / "out" / "last-run.json").read_text())
    assert summary["gate_coverage"] and summary["gate_recall"] and summary["metrics"]["R@5"] == 1.0
    assert set(summary["ranks"]) == {"q1", "q2", "q3", "q4"} and summary["acceptance"] is False
    assert str(lib.data_dir) not in json.dumps(summary)                # the summary carries no local paths


def test_the_runner_lists_a_missing_target_and_a_low_rank(runner, scored, lib, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBEDDER", "fake")
    code = _run(runner, scored, lib, tmp_path, scored["queries"])
    out = capsys.readouterr().out
    assert code == 1
    assert "gate 1, coverage: FAIL  4/5" in out and "q5    no entry for arxiv:9999.99999" in out
    assert "gate 2, recall@5 >= 0.95: FAIL" in out
    assert "queries not in the top 5:" in out and "q5    not in the top 100" in out
    assert out.strip().splitlines()[-1].startswith("FAIL")


def test_the_runner_ingests_through_the_command_line(runner, tmp_path, capsys, monkeypatch):
    """The whole path on generated PDFs: config init, `ingest --offline` in a child process, both gates."""
    from helpers.pdfgen import PAPERS, make_paper
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBEDDER", "fake")
    pdfs = tmp_path / "pdfs"
    make_paper(pdfs / "2025.hcinlp-1.8.pdf", **PAPERS["zebra"])
    make_paper(pdfs / "quantum.pdf", arxiv_stamp="2601.16443v2", **PAPERS["quantum"])
    make_paper(pdfs / "sourdough.pdf", **PAPERS["sourdough"])
    import hashlib
    bread_hash = hashlib.sha1((pdfs / "sourdough.pdf").read_bytes()).hexdigest()[:16]
    queries = [
        {"id": "a", "type": "topical", "targets": ["acl:2025.hcinlp-1.8"], "query": "satellite collars for herds on the savanna"},
        {"id": "b", "type": "topical", "targets": ["arxiv:2601.16443"], "query": "noise in superconducting qubits"},
        {"id": "c", "type": "known-item", "targets": ["hash:" + bread_hash], "query": "yeast and bacteria in bread starters"},
    ]
    cfg, qfile, data = tmp_path / "local.json", tmp_path / "q.json", tmp_path / "scratch-data"
    cfg.write_text(json.dumps({"roots": [str(pdfs)], "bib_files": [], "data_dir": str(data)}))
    qfile.write_text(json.dumps(queries))
    code = runner.main(["--config", str(cfg), "--queries", str(qfile), "--out", str(tmp_path / "out"), "--fake-embedder"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "gate 1, coverage: PASS  3/3" in out and "gate 2, recall@5 >= 0.95: PASS" in out
    assert "3 entries, 3 files" in out
    assert (data / "library").is_dir() and (data / "index" / "manifest.json").is_file()
    summary = json.loads((tmp_path / "out" / "last-run.json").read_text())
    assert summary["ranks"] == {"a": 1, "b": 1, "c": 1} and summary["ingest"]["new"] == 3
