"""The prior-work-search skill keeps its contract with both callers. (tests/plugin checks what every skill must.)"""
import re
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "prior-work-search" / "SKILL.md"


def _body() -> str:
    text = SKILL.read_text(encoding="utf-8")
    return text.split("\n---\n", 1)[1]


def _template(body: str) -> str:
    return re.search(r"```markdown\n(.*?)\n```", body, re.S).group(1)


def test_both_callers_and_their_files_are_named():
    body = _body()
    for name in ("claims-ledger.md", "novelty.md", "intake.md", "prior-work.md", "full", "quick", "Embargo"):
        assert name in body
    for part in ("Problem", "Method", "Setting", "Claimed effect"):
        assert f"**{part}:**" in body


def test_it_never_hands_down_a_novelty_verdict():
    body = _body()
    assert 'Never the word "novel"' in body and "no close match found in this search" in body
    template = _template(body)
    assert not re.search(r"\bnovel", template, re.I)
    assert "no close match found in this search" in template


def test_the_output_puts_dangerous_overlaps_first_then_the_table_then_the_searches():
    template = _template(_body())
    order = [template.index(h) for h in ("## Dangerous overlaps", "## Closest work by part", "## Searches run",
                                         "## Papers read")]
    assert order == sorted(order)
    assert "| Part | Closest paper(s) | Overlap | Quoted passage (page) | Difference | Confidence |" in template
    assert "| # | Where | Query | Results kept | Deferred |" in template


def test_library_first_then_sources_then_hops_then_full_reads():
    body = _body()
    steps = [body.index(s) for s in ('brutal-scholar search "<phrasing>"', 'brutal-scholar sources search "<phrasing>" -k 10',
                                     "brutal-scholar sources refs", "brutal-scholar sources fetch")]
    assert steps == sorted(steps)
    assert "<!-- page N -->" in body and '"abstract only"' in body and "NOT_OPEN_ACCESS" in body


def test_every_online_call_carries_the_purpose_tag():
    calls = re.findall(r"brutal-scholar sources (\w+)[^\n`]*", _body())
    lines = re.findall(r"brutal-scholar sources \w+[^\n`]*", _body())
    assert {"search", "refs", "cites", "fetch", "get", "budget"} <= set(calls)
    for line in lines:
        if " budget" in line or "--embargo" in line:
            continue
        assert "--purpose <tag>" in line, line


def test_queries_are_short_keywords_never_the_text_itself():
    body = _body()
    assert "3 to 8 words" in body and "300 characters" in body
    assert "Never paste a sentence from the draft" in body
