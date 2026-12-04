"""Learned rules: what the researcher's quarantine answers taught ingest. WORKSTREAM G owns this file.

`state/rules.json` is plain JSON the researcher can read and edit:

    {
      "skip_folders":       ["C:/Users/me/Downloads/slides", "posters"],   never walked
      "skip_name_patterns": ["lecture-*-slides.pdf"],                      never opened
      "treat_as_paper":     ["<sha1>", "C:/.../thesis.pdf"],               ingested whatever the scanner thought
      "treat_as_not_paper": ["<sha1>", "C:/.../handout.pdf"],              never ingested
      "skip_producers":     ["Microsoft PowerPoint"],                      applied by the scanner (PDF producer)
      "reconsider":         ["C:/.../cover_letter_generation.pdf"]         taken off the skip list by the researcher
    }

* `skip_folders`: an item with a slash is a folder path (it and everything under it);
  an item without one is a folder name, matched anywhere in the path.
* `skip_name_patterns`: globs on the file name (on the whole path when the glob has a slash).
* `treat_as_paper` / `treat_as_not_paper`: a file's SHA-1, a file path, a folder path, or a glob.
* `reconsider`: paths the researcher asked to look at again. Their file name no longer skips
  them, and a page that still reads as personal goes to the quarantine for an answer.

The whole dict is handed to `scan.iter_candidates`; ingest also applies the skip
rules itself, so they hold whatever the scanner does with them. Unknown keys are kept.
"""
from __future__ import annotations

import fnmatch
import os
import re

from .errors import BSError, UsageError
from .fsutil import read_json, write_json_atomic
from .journal import norm_path
from .paths import DataPaths

KEYS = ("skip_folders", "skip_name_patterns", "treat_as_paper", "treat_as_not_paper", "skip_producers", "reconsider")
_SHA1 = re.compile(r"^[0-9a-f]{40}$")
MIN_PATTERN_LITERALS = 3


def empty_rules() -> dict:
    return {k: [] for k in KEYS}


def load_rules(paths: DataPaths) -> dict:
    try:
        data = read_json(paths.rules, default=None)
    except ValueError:
        raise BSError(f"{paths.rules} is not valid JSON, so the learned rules cannot be read.",
                      "Fix the file by hand, or delete it to start with no rules.", code="BAD_RULES")
    rules = empty_rules()
    if isinstance(data, dict):
        for k, v in data.items():
            rules[k] = [str(x) for x in v] if k in KEYS and isinstance(v, list) else v
        for k in KEYS:
            if not isinstance(rules.get(k), list):
                rules[k] = []
    return rules


def save_rules(paths: DataPaths, rules: dict) -> None:
    write_json_atomic(paths.rules, rules)


def _same(a: str, b: str) -> bool:
    return norm_path(a) == norm_path(b)


def add_rule(rules: dict, key: str, value: str) -> bool:
    """Add one value to one list. False when it was already there."""
    if any(_same(v, value) for v in rules.setdefault(key, [])):
        return False
    rules[key].append(value)
    return True


def remove_rule(rules: dict, key: str, value: str) -> bool:
    before = rules.get(key) or []
    rules[key] = [v for v in before if not _same(v, value)]
    return len(rules[key]) != len(before)


# -- matching --------------------------------------------------------------------
def _glob_match(pattern: str, path_n: str) -> bool:
    pat = pattern.replace("\\", "/").casefold()
    target = path_n if "/" in pat else path_n.rsplit("/", 1)[-1]
    return fnmatch.fnmatchcase(target, pat)


def skips(rules: dict, path: str) -> str | None:
    """Why the skip rules leave this file unopened, or None."""
    p = norm_path(path)
    folder, _, _name = p.rpartition("/")
    parts = folder.split("/")
    for item in rules.get("skip_folders") or []:
        f = norm_path(item)
        if not f:
            continue
        if "/" in f:
            if folder == f or folder.startswith(f + "/"):
                return f"skip_folders: {item}"
        elif f in parts:
            return f"skip_folders: {item}"
    for item in rules.get("skip_name_patterns") or []:
        if item and _glob_match(item, p):
            return f"skip_name_patterns: {item}"
    return None


def _how(items, path: str, sha1: str | None) -> str | None:
    """How a treat-as list names this file: "file" (its SHA-1 or its path), "folder", "pattern", or None."""
    p = norm_path(path)
    best = None
    for item in items or []:
        if not item:
            continue
        low = item.strip().casefold()
        if _SHA1.match(low):
            if sha1 and low == sha1.casefold():
                return "file"
            continue
        n = norm_path(item)
        if n == p:
            return "file"
        if "/" in n and p.startswith(n + "/"):
            best = best or "folder"
        elif _glob_match(item, p):          # a bare name is a pattern too: it matches that name in any folder
            best = best or "pattern"
    return best


def says_paper(rules: dict, path: str, sha1: str | None = None) -> str | None:
    return _how(rules.get("treat_as_paper"), path, sha1)


def says_not_paper(rules: dict, path: str, sha1: str | None = None) -> str | None:
    return _how(rules.get("treat_as_not_paper"), path, sha1)


def wants_reconsider(rules: dict, path: str) -> bool:
    p = norm_path(path)
    return any(norm_path(x) == p for x in rules.get("reconsider") or [])


# -- rules from answers ------------------------------------------------------------
def pattern_for(name: str) -> str:
    """A glob for "files named like this one": runs of digits become `*`.

    `lecture-03-slides.pdf` gives `lecture-*-slides.pdf`. A name that would turn into
    a glob matching nearly anything (`2301.12345.pdf`) stays the exact name.
    """
    def literal(text: str) -> str:
        return re.sub(r"([*?\[\]])", r"[\1]", text)       # glob characters in the name stay literal

    stem, ext = os.path.splitext(name)
    pieces = re.split(r"(\d+)", stem)
    letters = sum(len(re.findall(r"[^\W\d_]", p)) for p in pieces if not p.isdigit())
    if letters < MIN_PATTERN_LITERALS:
        return literal(name)
    glob = "".join("*" if p.isdigit() else literal(p) for p in pieces)
    return glob + literal(ext)


def check_pattern(pattern: str) -> str:
    """Refuse a glob so broad it would hide the whole library."""
    pattern = pattern.strip()
    literal = re.sub(r"\.pdf$", "", pattern, flags=re.I)
    if len(re.findall(r"[^\W_]", re.sub(r"\[[^\]]*\]", "", literal))) < MIN_PATTERN_LITERALS:
        raise UsageError(f"The pattern {pattern!r} would match almost every file.",
                         "Give a pattern with at least three letters or digits, such as 'lecture-*-slides.pdf'.")
    return pattern
