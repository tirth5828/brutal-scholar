"""Learned rules: what the researcher's quarantine answers taught ingest. WORKSTREAM G owns this file.

One file, `state/rules.json`, and one shape: the one `scan.py` documents and
compiles (`scan.Rules`). The scanner applies the rules while it walks and probes;
this module reads and writes the file for ingest, turns an answer into a rule,
and answers the questions ingest asks about one path. Every question is answered
by `scan.Rules`, so the two modules cannot disagree.

    {
      "schema": 1,
      "skip_folders":       ["C:/Users/me/Downloads/slides", "posters"],   never walked
      "skip_name_patterns": ["lecture-*-slides.pdf"],                      never opened
      "treat_as_paper":     ["<sha1>", "C:/.../thesis.pdf"],               ingested whatever the scanner thought
      "treat_as_not_paper": ["<sha1>", "C:/.../handout.pdf"],              never ingested
      "skip_producers":     ["Microsoft PowerPoint"],                      not a paper, by the PDF's producer
      "reconsider":         ["C:/.../cover_letter_generation.pdf"]         taken off the skip list by the researcher
    }

An item is a string, or an object holding the value under the key's field name
(`path`, `name`, `pattern`, `sha1`, `producer`) next to anything else, such as
when and why the rule was made. Unknown keys are kept on rewrite.

What ingest adds to the scanner's reading of the two treat-as lists: an item
that is a FOLDER path, or a file-name GLOB, settles files the scanner was unsure
about and nothing else. A file named exactly (its path or its SHA-1) is settled
whatever the scanner thought; a personal verdict gives way only to that.
"""
from __future__ import annotations

import fnmatch
import os
import re

from . import scan
from .errors import UsageError
from .fsutil import write_json_atomic
from .journal import norm_path
from .paths import DataPaths

KEYS = scan.RULE_KEYS
FIELDS = scan.RULE_ITEM_FIELDS
MIN_PATTERN_LITERALS = 3
_SHA1ISH = re.compile(r"^[0-9a-f]{12,40}$", re.I)


def empty_rules() -> dict:
    return scan.empty_rules()


def load_rules(paths: DataPaths) -> dict:
    """The rules file as a dict with every key present. Unreadable JSON is an error (BAD_RULES), never ignored."""
    rules = scan.load_rules(paths.rules)
    for k in KEYS:
        v = rules.get(k)
        if isinstance(v, (str, dict)):
            rules[k] = [v]
        elif not isinstance(v, list):
            rules[k] = []
    return rules


def save_rules(paths: DataPaths, rules: dict) -> None:
    write_json_atomic(paths.rules, rules)


def values(rules: dict, key: str) -> list[str]:
    """The plain values of one list, whether its items are strings or objects."""
    return scan._rule_items(rules, key, FIELDS.get(key, ()))


def _item_values(key: str, item) -> list[str]:
    return scan._rule_items({key: [item]}, key, FIELDS.get(key, ()))


def _same(a: str, b: str) -> bool:
    return norm_path(a) == norm_path(b)


def add_rule(rules: dict, key: str, value: str) -> bool:
    """Add one value to one list. False when it was already there."""
    if any(_same(v, value) for v in values(rules, key)):
        return False
    if not isinstance(rules.get(key), list):
        rules[key] = []
    rules[key].append(value)
    return True


def remove_rule(rules: dict, key: str, value: str) -> bool:
    before = rules.get(key) if isinstance(rules.get(key), list) else []
    rules[key] = [item for item in before if not any(_same(v, value) for v in _item_values(key, item))]
    return len(rules[key]) != len(before)


# -- matching --------------------------------------------------------------------
def skips(rules: dict, path: str) -> str | None:
    """Why the skip rules leave this file unopened, or None.

    For a path ingest holds outside a walk (a library file being revisited, a
    quarantined file). During a walk the scanner applies the same rules itself.
    """
    compiled = scan.Rules.of(rules)
    folder, name = os.path.split(path.replace("\\", "/"))
    if compiled.under_skipped_path(folder):
        return "skip_folders"
    if any(part.casefold() in compiled.skip_folder_names for part in folder.split("/") if part):
        return "skip_folders"
    if not compiled.accepts(path=path) and compiled.skips_name(name, path):
        return "skip_name_patterns"
    return None


def _how(rules: dict, key: str, path: str, sha1: str | None) -> str | None:
    """How a treat-as list names this file: "file" (its SHA-1 or its path), "folder", "pattern", or None."""
    p = norm_path(path)
    name = p.rsplit("/", 1)[-1]
    best = None
    for item in values(rules, key):
        if _SHA1ISH.match(item):
            if sha1 and sha1.lower().startswith(item.lower()):
                return "file"
            continue
        n = norm_path(item)
        if n == p:
            return "file"
        if "/" in n and p.startswith(n + "/"):
            best = best or "folder"
        elif fnmatch.fnmatchcase(p if "/" in n else name, n):      # a bare name matches that name in any folder
            best = best or "pattern"
    return best


def says_paper(rules: dict, path: str, sha1: str | None = None) -> str | None:
    return _how(rules, "treat_as_paper", path, sha1)


def says_not_paper(rules: dict, path: str, sha1: str | None = None) -> str | None:
    return _how(rules, "treat_as_not_paper", path, sha1)


def wants_reconsider(rules: dict, path: str) -> bool:
    return scan.Rules.of(rules).reconsiders(path)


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
