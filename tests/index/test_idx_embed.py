"""Embedders and the `models` command. The real model is loaded only by the one slow test."""
import os
from pathlib import Path

import numpy as np
import pytest

from brutal_scholar import embed as embed_mod
from brutal_scholar.contracts import EMBED_DIM, EMBED_MODEL, EMBED_QUERY_PREFIX, Embedder
from brutal_scholar.embed import (FakeEmbedder, FastEmbedder, current_fingerprint, fastembed_fingerprint,
                                  get_embedder, model_dir, model_present, model_status, threads_setting)
from brutal_scholar.errors import BSError


def _plant_model(size: int = 2048) -> Path:
    """A folder shaped like fastembed's cache of the model (the files are dummies)."""
    snap = model_dir() / "snapshots" / "0123abcd"
    snap.mkdir(parents=True)
    (snap / "model_optimized.onnx").write_bytes(b"\0" * size)
    (snap / "tokenizer.json").write_text("{}", encoding="utf-8")
    (snap / "config.json").write_text("{}", encoding="utf-8")
    return snap


# ------------------------------------------------------------------ the fake embedder
def test_fake_embedder_meets_the_contract():
    emb = get_embedder()
    assert isinstance(emb, FakeEmbedder) and isinstance(emb, Embedder)
    assert emb.fingerprint == "fake:384" == current_fingerprint()
    docs = emb.docs(["zebra herds on the savanna", "quantum circuits", ""])
    assert docs.shape == (3, EMBED_DIM) and docs.dtype == np.float32
    assert np.allclose(np.linalg.norm(docs[:2], axis=1), 1.0, atol=1e-5) and not docs[2].any()
    q = emb.queries(["savanna zebra"])
    assert q.shape == (1, EMBED_DIM)
    assert float(q[0] @ docs[0]) > float(q[0] @ docs[1])
    assert np.array_equal(emb.docs(["same text"]), FakeEmbedder().docs(["same text"]))       # deterministic
    assert emb.docs([]).shape == (0, EMBED_DIM)


# ------------------------------------------------------------------ fingerprint and settings
def test_the_fingerprint_names_library_model_dim_and_prefixes(monkeypatch):
    from importlib.metadata import version
    fp = fastembed_fingerprint()
    assert fp.startswith(f"fastembed-{version('fastembed')}:{EMBED_MODEL}:{EMBED_DIM}:prefix-") and fp.endswith(":l2")
    monkeypatch.setattr(embed_mod, "EMBED_QUERY_PREFIX", EMBED_QUERY_PREFIX + "x")
    assert fastembed_fingerprint() != fp
    monkeypatch.setattr(embed_mod, "EMBED_QUERY_PREFIX", EMBED_QUERY_PREFIX)
    monkeypatch.setattr(embed_mod, "EMBED_DOC_PREFIX", "passage: ")
    assert fastembed_fingerprint() != fp
    monkeypatch.setattr(embed_mod, "EMBED_DOC_PREFIX", "")
    monkeypatch.setattr(embed_mod, "fastembed_version", lambda: "9.9.9")
    assert fastembed_fingerprint() != fp and "fastembed-9.9.9:" in fastembed_fingerprint()


def test_current_fingerprint_follows_the_embedder_setting(monkeypatch):
    assert current_fingerprint() == "fake:384"
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER")
    assert current_fingerprint() == fastembed_fingerprint()          # computed without loading anything


def test_threads_setting(monkeypatch):
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBED_THREADS", raising=False)
    assert threads_setting() is None and threads_setting(4) == 4
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBED_THREADS", "8")
    assert threads_setting() == 8 and threads_setting(2) == 2
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBED_THREADS", "lots")
    assert threads_setting() is None


def test_the_cache_folder_name_is_the_one_fastembed_uses():
    """Our constants must match the installed fastembed's description of the model."""
    from fastembed import TextEmbedding
    from huggingface_hub.file_download import repo_folder_name
    desc = next(m for m in TextEmbedding.list_supported_models() if m["model"] == EMBED_MODEL)
    assert desc["sources"]["hf"] == embed_mod.HF_REPO
    assert desc["model_file"] == embed_mod.MODEL_FILE and desc["dim"] == EMBED_DIM
    assert model_dir().name == repo_folder_name(repo_id=embed_mod.HF_REPO, repo_type="model")
    assert model_dir().name == "models--Qdrant--bge-small-en-v1.5-onnx-Q"
    assert model_dir().parent == Path(os.environ["BRUTAL_SCHOLAR_HOME"]) / "models" / "fastembed"


# ------------------------------------------------------------------ never a silent download
def test_a_missing_model_is_an_error_with_a_fix_not_a_download(monkeypatch):
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER")
    assert not model_present()

    def no_fastembed(*a, **k):
        raise AssertionError("fastembed was reached")
    monkeypatch.setattr(embed_mod, "_fetch_with_fastembed", no_fastembed)
    for make in (FastEmbedder, get_embedder):
        with pytest.raises(BSError) as err:
            make()
        assert err.value.code == "MODEL_MISSING" and err.value.exit_code == 1
        assert "brutal-scholar models pull" in err.value.fix


def test_index_sync_reports_the_missing_model(cli, lib, three, monkeypatch):
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER")
    code, out = cli("index", "sync")
    assert code == 1 and out["error"]["code"] == "MODEL_MISSING" and "models pull" in out["error"]["fix"]
    assert not lib.paths.index_manifest.exists()
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBEDDER", "fake")
    assert cli("index", "sync")[1]["data"]["added"] == 3


def test_a_present_model_is_loaded_offline(monkeypatch):
    """With the files on disk the loader gets local_files_only and the hub is switched off first."""
    import fastembed
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER")
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")                          # restored after the test
    monkeypatch.setenv("BRUTAL_SCHOLAR_EMBED_THREADS", "3")
    _plant_model()
    seen = {}

    class FakeTextEmbedding:
        def __init__(self, name, **kwargs):
            seen.update(name=name, offline=os.environ.get("HF_HUB_OFFLINE"), **kwargs)

        def embed(self, texts, batch_size):
            seen["batch_size"] = batch_size
            seen["texts"] = list(texts)
            return [np.ones(EMBED_DIM, dtype=np.float32) * 2 for _ in texts]
    monkeypatch.setattr(fastembed, "TextEmbedding", FakeTextEmbedding)
    emb = FastEmbedder()
    assert seen["name"] == EMBED_MODEL and seen["local_files_only"] is True and seen["offline"] == "1"
    assert seen["cache_dir"] == str(model_dir().parent) and seen["threads"] == 3
    assert emb.fingerprint == fastembed_fingerprint()
    q = emb.queries(["what is a zebra"])
    assert seen["texts"] == [EMBED_QUERY_PREFIX + "what is a zebra"] and seen["batch_size"] == 32
    assert np.allclose(np.linalg.norm(q, axis=1), 1.0, atol=1e-5)      # normalised here, whatever the model returns
    emb.docs(["a document"])
    assert seen["texts"] == ["a document"]                             # documents get no prefix


def test_a_model_that_will_not_load_is_reported_with_a_fix(monkeypatch):
    import fastembed
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER")
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    _plant_model()

    def broken(*a, **k):
        raise ValueError("Could not load model from any source.")
    monkeypatch.setattr(fastembed, "TextEmbedding", broken)
    with pytest.raises(BSError) as err:
        FastEmbedder()
    assert err.value.code == "MODEL_BROKEN" and "models pull --force" in err.value.fix


# ------------------------------------------------------------------ the models command
def test_models_status_when_absent(cli):
    code, out = cli("models", "status", data=False)
    assert code == 0
    st = out["data"]
    assert st["present"] is False and st["size_bytes"] == 0 and st["model"] == EMBED_MODEL
    assert st["path"].endswith("models/fastembed/models--Qdrant--bge-small-en-v1.5-onnx-Q")
    assert "models pull" in st["fix"] and st["fingerprint"] == "fake:384" and st["embedder"] == "fake"


def test_models_status_when_present(cli, monkeypatch):
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER")
    _plant_model(size=3_000_000)
    code, out = cli("models", "status", data=False)
    st = out["data"]
    assert code == 0 and st["present"] is True and "fix" not in st
    assert st["size_bytes"] == 3_000_000 + 4 and st["size_mb"] == 3.0
    assert st["fingerprint"] == fastembed_fingerprint() and st["embedder"] == "fastembed" and st["dim"] == 384
    assert model_status()["present"] is True


def test_models_needs_an_action(cli):
    code, out = cli("models", data=False)
    assert code == 2 and out["error"]["code"] == "USAGE"


def test_models_pull_downloads_nothing_when_the_model_is_here(cli, monkeypatch):
    _plant_model()

    def no_download(cache):
        raise AssertionError("a download was started")
    monkeypatch.setattr(embed_mod, "_fetch_with_fastembed", no_download)
    code, out = cli("models", "pull", data=False)
    assert code == 0 and out["data"]["downloaded"] is False and out["data"]["present"] is True


def test_models_pull_states_the_size_and_downloads_without_a_token(monkeypatch, capsys):
    from brutal_scholar.cli import main
    monkeypatch.setenv("HF_TOKEN", "planted-secret-value")
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "0")
    seen = {}

    def fake_fetch(cache):
        seen["cache"] = Path(cache)
        seen["token_in_env"] = "HF_TOKEN" in os.environ
        seen["implicit_off"] = os.environ.get("HF_HUB_DISABLE_IMPLICIT_TOKEN")
        _plant_model()
    monkeypatch.setattr(embed_mod, "_fetch_with_fastembed", fake_fetch)
    assert main(["--json", "models", "pull"]) == 0
    captured = capsys.readouterr()
    assert "about 67 MB" in captured.err and "anonymously" in captured.err
    assert "planted-secret-value" not in captured.out + captured.err
    assert seen == {"cache": model_dir().parent, "token_in_env": False, "implicit_off": "1"}
    import json
    data = json.loads(captured.out)["data"]
    assert data["downloaded"] is True and data["present"] is True


def test_models_pull_reports_a_failed_download(cli, monkeypatch):
    def fail(cache):
        raise OSError("network access is blocked in tests")
    monkeypatch.setattr(embed_mod, "_fetch_with_fastembed", fail)
    code, out = cli("models", "pull", data=False)
    assert code == 1 and out["error"]["code"] == "MODEL_DOWNLOAD_FAILED" and "models pull" in out["error"]["fix"]
    assert not model_present()


def test_models_pull_force_keeps_the_old_copy_when_the_download_fails(cli, monkeypatch):
    snap = _plant_model()

    def fail(cache):
        assert not model_present()                                     # the old copy was set aside first
        raise OSError("no route")
    monkeypatch.setattr(embed_mod, "_fetch_with_fastembed", fail)
    code, out = cli("models", "pull", "--force", data=False)
    assert code == 1 and out["error"]["code"] == "MODEL_DOWNLOAD_FAILED"
    assert model_present() and (snap / "model_optimized.onnx").is_file()
    assert [p.name for p in model_dir().parent.iterdir()] == [model_dir().name]

    def succeed(cache):
        new = model_dir() / "snapshots" / "ffff0000"
        new.mkdir(parents=True)
        (new / "model_optimized.onnx").write_bytes(b"\1" * 10)
        (new / "tokenizer.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(embed_mod, "_fetch_with_fastembed", succeed)
    code, out = cli("models", "pull", "--force", data=False)
    assert code == 0 and out["data"]["downloaded"] is True
    assert [p.name for p in (model_dir() / "snapshots").iterdir()] == ["ffff0000"]
    assert [p.name for p in model_dir().parent.iterdir()] == [model_dir().name]


def test_models_pull_refuses_when_the_hub_is_switched_off(cli, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    code, out = cli("models", "pull", data=False)
    assert code == 1 and out["error"]["code"] == "MODEL_OFFLINE"


# ------------------------------------------------------------------ the real model (not run by default)
@pytest.mark.slow
def test_the_real_model_loads_offline_and_ranks_the_right_paper(monkeypatch, tmp_path):
    """Loads bge-small from ~/.brutal-scholar. The network guard stays on, so any fetch would fail the test."""
    monkeypatch.setenv("BRUTAL_SCHOLAR_HOME", str(Path.home() / ".brutal-scholar"))
    monkeypatch.delenv("BRUTAL_SCHOLAR_EMBEDDER", raising=False)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    if not model_present():
        pytest.skip("the model is not downloaded; run `brutal-scholar models pull`")
    emb = get_embedder(threads=4)
    assert isinstance(emb, FastEmbedder) and emb.fingerprint == fastembed_fingerprint()
    docs = emb.docs(["Tracking Zebra Migration with Low-Cost Collars. Zebra herds cross the savanna every season.",
                     "Error Mitigation for Shallow Quantum Circuits. Noise limits near-term quantum processors.",
                     "Fermentation Dynamics in Sourdough Starters. Starters host yeast and lactic acid bacteria."])
    q = emb.queries(["where do striped African equids travel during the dry months",
                     "making results from noisy qubits more accurate"])
    assert docs.shape == (3, EMBED_DIM) and q.shape == (2, EMBED_DIM) and docs.dtype == np.float32
    assert np.allclose(np.linalg.norm(docs, axis=1), 1.0, atol=1e-4)
    scores = q @ docs.T
    assert scores[0].argmax() == 0 and scores[1].argmax() == 1
    # The query prefix matters: the same sentence embeds differently as a query and as a document.
    assert not np.allclose(emb.queries(["zebra migration"]), emb.docs(["zebra migration"]), atol=1e-3)

    # The same model behind the real index: paraphrased questions find their papers, with no shared title word.
    from brutal_scholar.index import Index
    from brutal_scholar.model import Entry
    from brutal_scholar.paths import DataPaths
    from brutal_scholar.store import Store
    from helpers.pdfgen import PAPERS
    paths = DataPaths(tmp_path / "data").ensure()
    store = Store(paths)
    made = {name: store.create(Entry(title=p["title"], abstract=p["abstract"])) for name, p in PAPERS.items()}
    index = Index(paths, store)                                # no embedder handed in: get_embedder() loads the model
    report = index.sync()
    assert report.rows == 3 and index.status()["manifest"]["embedder"] == fastembed_fingerprint()
    for query, name in (("where do striped African equids travel when the rains come", "zebra"),
                        ("making results from noisy qubits more accurate", "quantum"),
                        ("which microbes live in the dough bakers keep feeding", "sourdough")):
        hits = index.search(query, k=3)
        assert hits[0].entry_id == made[name].id and 0.3 < hits[0].score <= 1.0
    like = index.similar(made["zebra"].id)
    assert made["zebra"].id not in [h.entry_id for h in like] and len(like) == 2
