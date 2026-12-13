"""Limits as venues state them, read into numbers the package checks."""
import pytest

from brutal_scholar.submission import parse_limit


@pytest.mark.parametrize("text, expected", [
    ("250 words", [("words", "max", 250)]),
    ("Abstract: up to 250-word", [("words", "max", 250)]),
    ("1,500 characters including spaces", [("characters", "max", 1500)]),
    ("max 300 chars", [("characters", "max", 300)]),
    ("up to 5 keywords", [("items", "max", 5)]),
    ("between 3 and 5 keywords", [("items", "max", 5)]),
    ("choose 3 subject areas", [("items", "max", 3)]),
    ("at least 3 keywords", [("items", "min", 3)]),
    ("50 MB", [("bytes", "max", 50_000_000)]),
    ("2.5MB", [("bytes", "max", 2_500_000)]),
    ("1 MiB", [("bytes", "max", 1_048_576)]),
    ("9 pages", [("pages", "max", 9)]),
    ("250 words (about 1500 characters)", [("words", "max", 250), ("characters", "max", 1500)]),
    ("", []),
    ("see the call for papers", []),
])
def test_limits_parse(text, expected):
    got = [(lim["unit"], "min" if "min" in lim else "max", lim.get("min", lim.get("max"))) for lim in parse_limit(text)]
    assert got == expected
