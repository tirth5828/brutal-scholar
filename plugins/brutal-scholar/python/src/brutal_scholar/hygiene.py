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
# Settings, not secrets: names that contain a marker ("TOKEN") but hold a switch or a
# count. Exact names only, compared in upper case. They are never reported and never removed.
_NOT_SECRETS = frozenset({
    "HF_HUB_DISABLE_IMPLICIT_TOKEN",    # a switch; scrub() sets it so no stored token is attached
    "TOKENIZERS_PARALLELISM",           # a switch for the tokenizers library; scrub() sets a default
    "MAX_THINKING_TOKENS",              # Claude Code settings: a number of tokens, not a token
    "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
    "MAX_MCP_OUTPUT_TOKENS",
})


def key_like_names(environ=None) -> list[str]:
    """Names (never values) of key-like variables in the environment."""
    environ = os.environ if environ is None else environ
    out = []
    for name in environ:
        up = name.upper()
        if up.startswith(_KEEP_PREFIX) or up in _NOT_SECRETS:
            continue
        if up in _EXACT or any(m in up for m in _MARKERS):
            out.append(name)
    return sorted(out)


# Names (never values) that scrub() removed in this process, so `doctor` can report them.
SCRUBBED: list[str] = []


def scrub() -> list[str]:
    """Drop key-like variables from this process. Returns the names dropped.

    The switches set below are in `_NOT_SECRETS`, so a second call does not remove
    them, and a value the user chose for TOKENIZERS_PARALLELISM is kept.
    """
    names = key_like_names()
    for name in names:
        os.environ.pop(name, None)
        if name not in SCRUBBED:
            SCRUBBED.append(name)
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    return names
