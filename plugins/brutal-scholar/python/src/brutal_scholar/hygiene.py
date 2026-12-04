"""Key hygiene. brutal-scholar is key-free: it must never pick a credential up by accident.

`scrub()` runs before any third-party import. It removes key-like variables from
this process's environment WITHOUT reading their values, and stops the Hugging
Face client from attaching a token it finds on the machine.
"""
from __future__ import annotations

import os

_MARKERS = ("API_KEY", "APIKEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")
_EXACT = {"OPENREVIEW_USERNAME", "OPENREVIEW_PASSWORD", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN",
          "S2_API_KEY", "SEMANTIC_SCHOLAR_API_KEY"}
# Our own, non-secret settings are never removed.
_KEEP_PREFIX = "BRUTAL_SCHOLAR_"


def key_like_names(environ=None) -> list[str]:
    """Names (never values) of key-like variables in the environment."""
    environ = os.environ if environ is None else environ
    out = []
    for name in environ:
        up = name.upper()
        if up.startswith(_KEEP_PREFIX):
            continue
        if up in _EXACT or any(m in up for m in _MARKERS):
            out.append(name)
    return sorted(out)


# Names (never values) that scrub() removed in this process, so `doctor` can report them.
SCRUBBED: list[str] = []


def scrub() -> list[str]:
    """Drop key-like variables from this process. Returns the names dropped."""
    names = key_like_names()
    for name in names:
        os.environ.pop(name, None)
        if name not in SCRUBBED:
            SCRUBBED.append(name)
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    return names
