#!/usr/bin/env python3
"""Fail when a tracked file holds something that must not be published.

Three checks, each found once in this repo before a release:

* the owner's own name used as data: the name is read from LICENSE
  ("Copyright (c) <year> <Name>"), so this file never has to contain it;
* a home-folder path of the owner or of the user running the check
  (C:/Users/<name>, /Users/<name>, /home/<name>);
* key-like text: a variable named like a key, secret, token or password
  assigned a long string that mixes letters and digits.

Usage: python scripts/check_public.py [--staged]
Run from the repository root (the folder holding LICENSE). With --staged it
reads only the files staged for commit, for a pre-commit hook. Exit 0 when
clean, 1 with one line per finding.
"""
from __future__ import annotations

import getpass
import re
import subprocess
import sys
from pathlib import Path

# Where the owner's name belongs: the licence and the plugin's author fields.
NAME_ALLOWED = {"LICENSE", ".claude-plugin/marketplace.json", "plugins/brutal-scholar/.claude-plugin/plugin.json"}
# Account names that identify nobody (CI runners, container defaults).
GENERIC_USERS = {"runner", "runneradmin", "user", "admin", "root", "vscode", "codespace"}

HOME = re.compile(r"(?:\b[A-Za-z]:[\\/]+Users|/Users|/home)[\\/]+([^\\/\s\"'<>|*]+)", re.IGNORECASE)
KEYLIKE = re.compile(
    r"""(?ix)\b[\w.-]*(?:api[_-]?key|secret|token|passw(?:or)?d)[\w.-]*\b\s*[:=]\s*["']([^"'\s]{16,})["']""")


def tracked_files(staged: bool) -> list[str]:
    cmd = (["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "--relative"] if staged
           else ["git", "ls-files"])
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode == 0:
        return [line for line in done.stdout.splitlines() if line.strip()]
    # Not a git checkout (an exported tree): every file, less caches and environments.
    skip = {".git", "__pycache__", ".venv", ".pytest_cache", "node_modules"}
    root = Path.cwd()
    return [p.relative_to(root).as_posix() for p in root.rglob("*")
            if p.is_file() and not skip.intersection(p.relative_to(root).parts)]


def owner_words(root: Path) -> set[str]:
    licence = root / "LICENSE"
    if not licence.is_file():
        return set()
    m = re.search(r"Copyright\s*\(c\)\s*[\d\s,–-]*(.+)", licence.read_text(encoding="utf-8", errors="replace"))
    return {w.lower() for w in re.findall(r"[^\W\d_]{3,}", m.group(1))} if m else set()


def read_text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:4096]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def check(root: Path, files: list[str]) -> list[str]:
    names = owner_words(root)
    me = getpass.getuser().lower()
    people = names | ({me} if me not in GENERIC_USERS else set())
    name_re = re.compile(r"\b(" + "|".join(map(re.escape, sorted(names))) + r")\b", re.IGNORECASE) if names else None
    findings = []
    for rel in files:
        if rel == "scripts/check_public.py":
            continue
        text = read_text(root / rel)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if name_re and rel not in NAME_ALLOWED and name_re.search(line):
                findings.append(f"{rel}:{n}: the owner's name (use a made-up name in data and examples)")
            for m in HOME.finditer(line):
                if m.group(1).lower() in people:
                    findings.append(f"{rel}:{n}: a real home-folder path ({m.group(0)})")
            for m in KEYLIKE.finditer(line):
                value = m.group(1)
                if re.search(r"\d", value) and re.search(r"[A-Za-z]", value):
                    findings.append(f"{rel}:{n}: key-like text (rename the variable or the value if it is not a key)")
    return findings


def main(argv: list[str]) -> int:
    root = Path.cwd()
    findings = check(root, tracked_files("--staged" in argv))
    for f in findings:
        print(f)
    if findings:
        print(f"\n{len(findings)} finding(s): fix each before publishing.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
