"""Helpers shared by the workstream E tests (imported as `idxkit`)."""
from brutal_scholar.embed import FakeEmbedder

LONG = ("This abstract is deliberately longer than two hundred characters so that it stands on its own as the "
        "document text and never pulls in the introduction. It talks about nothing in particular and repeats "
        "itself only a little, which is fine for a test fixture.")


def words(n_chars: int, stem: str = "w") -> str:
    """Exactly n_chars of distinct space-separated words: wa0 wa1 wa2 ..."""
    out, i = "", 0
    while len(out) < n_chars:
        out += f"{stem}{i} "
        i += 1
    return out[:n_chars]


class CountingEmbedder(FakeEmbedder):
    """A FakeEmbedder that remembers what it was asked to embed."""

    def __init__(self, fingerprint: str | None = None, fail_on_call: int | None = None):
        self.doc_calls: list[list[str]] = []
        self.query_calls: list[list[str]] = []
        self.fail_on_call = fail_on_call
        if fingerprint:
            self.fingerprint = fingerprint

    @property
    def doc_texts(self) -> list[str]:
        return [t for call in self.doc_calls for t in call]

    def docs(self, texts):
        self.doc_calls.append(list(texts))
        if self.fail_on_call is not None and len(self.doc_calls) == self.fail_on_call:
            raise RuntimeError("the embedder died")
        return super().docs(texts)

    def queries(self, texts):
        self.query_calls.append(list(texts))
        return super().queries(texts)
