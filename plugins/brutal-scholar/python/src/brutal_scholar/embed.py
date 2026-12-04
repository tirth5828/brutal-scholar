"""Embedders. WORKSTREAM E owns this file.

The real one is bge-small through fastembed, with the query prefix added by hand
exactly as the bake-off did. The fake one is deterministic and needs no model, so
unit tests never load ONNX. Set BRUTAL_SCHOLAR_EMBEDDER=fake to use it.

Loading never downloads. The model files live under `models_dir()/fastembed`;
when they are there the loader runs with the hub switched off, and when they are
not it raises MODEL_MISSING. `download_model()` (behind `brutal-scholar models
pull`) is the one place a download happens, and it sends no token.

Facts checked against fastembed 0.9.1 on 2026-12-04:
  * the cache folder of BAAI/bge-small-en-v1.5 is `models--Qdrant--bge-small-en-v1.5-onnx-Q`
    (the hub's folder name of fastembed's source repo), with the files under
    `snapshots/<revision>/` and the weights in `model_optimized.onnx`;
  * `TextEmbedding(..., local_files_only=True)` is accepted and never contacts the hub,
    and fastembed also reads HF_HUB_OFFLINE at load time;
  * the download path takes no `token` argument, so anonymity rests on
    HF_HUB_DISABLE_IMPLICIT_TOKEN, which the hub client reads when it is imported.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from .contracts import EMBED_DIM, EMBED_DOC_PREFIX, EMBED_MODEL, EMBED_QUERY_PREFIX, Embedder
from .errors import BSError
from .paths import models_dir

HF_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"      # fastembed's source repo for EMBED_MODEL
MODEL_FILE = "model_optimized.onnx"
MODEL_SIZE_MB = 67                               # what `models pull` says before it downloads
BATCH_SIZE = 32                                  # the bake-off's batch size
THREADS_ENV = "BRUTAL_SCHOLAR_EMBED_THREADS"     # a non-secret setting; unset means onnxruntime decides

_WORD = re.compile(r"[a-z0-9]+")


def _normalise(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return (m / n).astype(np.float32)


# -- the fake embedder -------------------------------------------------------------
class FakeEmbedder:
    """Hashed bag of words. Texts that share words get similar vectors; nothing else is claimed."""
    fingerprint = f"fake:{EMBED_DIM}"

    def _embed(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), EMBED_DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in _WORD.findall(t.lower()):
                if len(w) < 3:
                    continue
                h = int.from_bytes(hashlib.md5(w.encode()).digest()[:4], "little")
                out[i, h % EMBED_DIM] += 1.0
        return _normalise(out)

    def docs(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed(texts)

    def queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed(texts)


# -- where the real model lives ------------------------------------------------------
def fastembed_cache() -> Path:
    return models_dir() / "fastembed"


def model_dir() -> Path:
    """The hub-style cache folder of the model: models--<org>--<repo>."""
    return fastembed_cache() / ("models--" + HF_REPO.replace("/", "--"))


def model_snapshot() -> Path | None:
    """The snapshot folder holding the weights and the tokenizer, or None when the model is absent."""
    snaps = model_dir() / "snapshots"
    try:
        candidates = sorted(p for p in snaps.iterdir() if p.is_dir())
    except OSError:
        return None
    for snap in candidates:
        try:
            if (snap / MODEL_FILE).stat().st_size > 0 and (snap / "tokenizer.json").is_file():
                return snap
        except OSError:
            continue
    return None


def model_present() -> bool:
    return model_snapshot() is not None


def model_size_bytes() -> int:
    """Bytes the model takes on disk. Links are not followed, so a linked file counts once."""
    total = 0
    root = model_dir()
    if not root.is_dir():
        return 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(dirpath, name)
            try:
                if not os.path.islink(p):
                    total += os.path.getsize(p)
            except OSError:
                continue
    return total


def fastembed_version() -> str:
    """The installed fastembed version, read from package metadata (no heavy import)."""
    try:
        from importlib.metadata import version
        return version("fastembed")
    except Exception:
        return "?"


def _prefix_tag() -> str:
    return hashlib.sha1((EMBED_QUERY_PREFIX + "\x00" + EMBED_DOC_PREFIX).encode("utf-8")).hexdigest()[:8]


def fastembed_fingerprint() -> str:
    """Library version, model, dimension, both prefixes and the normalisation. Needs no model load."""
    return f"fastembed-{fastembed_version()}:{EMBED_MODEL}:{EMBED_DIM}:prefix-{_prefix_tag()}:l2"


def _use_fake() -> bool:
    return os.environ.get("BRUTAL_SCHOLAR_EMBEDDER", "").lower() == "fake"


def current_fingerprint() -> str:
    """The fingerprint `get_embedder()` would carry, without loading anything."""
    return FakeEmbedder.fingerprint if _use_fake() else fastembed_fingerprint()


def threads_setting(explicit: int | None = None, configured: int | None = None) -> int | None:
    """Threads for one onnxruntime session: the argument, else BRUTAL_SCHOLAR_EMBED_THREADS,
    else the data folder's `embed_threads` setting (`configured`), else unset."""
    if explicit:
        return max(1, int(explicit))
    raw = os.environ.get(THREADS_ENV, "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    try:
        if configured and int(configured) > 0:
            return int(configured)
    except (TypeError, ValueError):
        pass
    return None


def model_status() -> dict:
    """What `brutal-scholar models status` reports."""
    snap = model_snapshot()
    size = model_size_bytes()
    return {
        "model": EMBED_MODEL, "embedder": "fake" if _use_fake() else "fastembed",
        "present": snap is not None, "path": str(model_dir()).replace("\\", "/"),
        "size_bytes": size, "size_mb": round(size / 1_000_000, 1),
        "fingerprint": current_fingerprint(), "fastembed_version": fastembed_version(),
        "dim": EMBED_DIM, "threads": threads_setting(),
    }


# -- the real embedder -----------------------------------------------------------------
class FastEmbedder:
    """bge-small-en-v1.5 through fastembed. Loads from disk only; never downloads."""

    def __init__(self, threads: int | None = None, configured_threads: int | None = None):
        if not model_present():
            raise BSError(f"The embedding model {EMBED_MODEL} is not on this machine.",
                          f"Run `brutal-scholar models pull` (about {MODEL_SIZE_MB} MB, once).", code="MODEL_MISSING")
        # The files are here, so nothing may be fetched. Set before the hub client is imported.
        os.environ["HF_HUB_OFFLINE"] = "1"
        self.threads = threads_setting(threads, configured_threads)
        try:
            from fastembed import TextEmbedding
            self._m = TextEmbedding(EMBED_MODEL, cache_dir=str(fastembed_cache()), threads=self.threads,
                                    local_files_only=True)
        except Exception as exc:
            raise BSError(f"The embedding model could not be loaded ({type(exc).__name__}: {str(exc)[:200]}).",
                          "Run `brutal-scholar models pull --force` to fetch it again.", code="MODEL_BROKEN") from exc
        self.fingerprint = fastembed_fingerprint()

    def _embed(self, texts: Sequence[str]) -> np.ndarray:
        if not len(texts):
            return np.zeros((0, EMBED_DIM), dtype=np.float32)
        return _normalise(np.array(list(self._m.embed(list(texts), batch_size=BATCH_SIZE)), dtype=np.float32))

    def docs(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([EMBED_DOC_PREFIX + t for t in texts])

    def queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([EMBED_QUERY_PREFIX + t for t in texts])


def get_embedder(threads: int | None = None, configured_threads: int | None = None) -> Embedder:
    """`configured_threads` is the data folder's `embed_threads` setting; the env var and `threads` win over it."""
    if _use_fake():
        return FakeEmbedder()
    return FastEmbedder(threads=threads, configured_threads=configured_threads)


# -- the one download ------------------------------------------------------------------------
def _fetch_with_fastembed(cache: Path) -> None:
    """Let fastembed download and verify the model files into `cache` (no ONNX session is built)."""
    from fastembed import TextEmbedding
    TextEmbedding(EMBED_MODEL, cache_dir=str(cache), lazy_load=True)


def download_model(force: bool = False, progress: Callable[[str], None] | None = None) -> dict:
    """Fetch the model into the app home. THE ONLY place this package downloads a model.

    Anonymous: key-like variables are dropped by name and the hub client is told
    not to attach a token it finds on the machine.
    """
    say = progress or (lambda _msg: None)
    before = model_present()
    if before and not force:
        return {**model_status(), "downloaded": False, "note": "The model is already here; nothing was downloaded."}
    if os.environ.get("HF_HUB_OFFLINE", "").strip().upper() in {"1", "TRUE", "YES", "ON"}:
        raise BSError("HF_HUB_OFFLINE is set, so the model cannot be downloaded.",
                      "Unset HF_HUB_OFFLINE for this one command and run `brutal-scholar models pull` again.",
                      code="MODEL_OFFLINE")
    from .hygiene import scrub
    scrub()                                              # names only; also sets the implicit-token switch
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    try:                                                 # the switch is read at import; cover an earlier import
        from huggingface_hub import constants as hub_constants
        hub_constants.HF_HUB_DISABLE_IMPLICIT_TOKEN = True
    except Exception:
        pass
    cache = fastembed_cache()
    cache.mkdir(parents=True, exist_ok=True)
    aside = None
    if force and model_dir().is_dir():                   # keep the old copy until the new one is in place
        aside = model_dir().with_name(model_dir().name + f".old-{os.getpid()}")
        os.replace(model_dir(), aside)
    say(f"Downloading {EMBED_MODEL} (about {MODEL_SIZE_MB} MB) from huggingface.co/{HF_REPO}, anonymously, "
        f"into {str(cache)}")
    try:
        _fetch_with_fastembed(cache)
        if not model_present():
            raise RuntimeError("the model files are not where they should be")
    except Exception as exc:
        if aside is not None and not model_present():    # put the old copy back
            shutil.rmtree(model_dir(), ignore_errors=True)
            os.replace(aside, model_dir())
        raise BSError(f"The download failed ({type(exc).__name__}: {str(exc)[:200]}).",
                      "Check the connection and run `brutal-scholar models pull` again; a partial download resumes.",
                      code="MODEL_DOWNLOAD_FAILED") from exc
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)
    say("Model downloaded.")
    return {**model_status(), "downloaded": True, "note": "Downloaded anonymously (no token was sent)."}
