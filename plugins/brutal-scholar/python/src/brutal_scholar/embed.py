"""Embedders. WORKSTREAM E owns this file.

The real one is bge-small through fastembed, with the query prefix added by hand
exactly as the bake-off did. The fake one is deterministic and needs no model, so
unit tests never load ONNX. Set BRUTAL_SCHOLAR_EMBEDDER=fake to use it.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Sequence

import numpy as np

from .contracts import EMBED_DIM, EMBED_DOC_PREFIX, EMBED_MODEL, EMBED_QUERY_PREFIX, Embedder
from .paths import models_dir

_WORD = re.compile(r"[a-z0-9]+")


def _normalise(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return (m / n).astype(np.float32)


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


class FastEmbedder:
    def __init__(self, threads: int | None = None):
        import fastembed
        from fastembed import TextEmbedding
        cache = models_dir() / "fastembed"
        cache.mkdir(parents=True, exist_ok=True)
        self._m = TextEmbedding(EMBED_MODEL, cache_dir=str(cache), threads=threads)
        version = getattr(fastembed, "__version__", "?")
        self.fingerprint = f"fastembed-{version}:{EMBED_MODEL}:{EMBED_DIM}:q={len(EMBED_QUERY_PREFIX)}"

    def _embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, EMBED_DIM), dtype=np.float32)
        return _normalise(np.array(list(self._m.embed(list(texts), batch_size=32)), dtype=np.float32))

    def docs(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([EMBED_DOC_PREFIX + t for t in texts])

    def queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([EMBED_QUERY_PREFIX + t for t in texts])


def get_embedder() -> Embedder:
    if os.environ.get("BRUTAL_SCHOLAR_EMBEDDER", "").lower() == "fake":
        return FakeEmbedder()
    return FastEmbedder()
