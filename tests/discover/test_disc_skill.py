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


SKILLS = SKILL.parents[1]


def _skill(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[1]


def test_the_drafts_own_versions_are_set_aside_and_never_prior_work():
    body = _body()
    assert "brutal-scholar entry list --kind draft --json" in body
    assert body.index("Step 1b. Pin down the draft itself") < body.index('brutal-scholar search "<phrasing>"')
    assert "at least 90% alike" in body and "shares at least one name" in body
    assert "Drop the draft's own library entry" in body and "never as a candidate" in body
    assert "**by different authors**" in body and "never an overlap" in body
    template = _template(body)
    assert "## Versions of this draft found online" in template and "Note for technical-audit" in template
    assert template.index("## Dangerous overlaps") < template.index("## Versions of this draft found online") \
        < template.index("## Closest work by part")
    for name in ("technical-audit", "rubric-build", "score-and-verdict"):
        other = _skill(name)
        assert "different authors" in other and "Versions of this draft found online" in other, name
        assert re.search(r"identical(-| )prior(-| )result", other), name


def test_the_purpose_tag_is_the_review_folder_name_with_its_date():
    from brutal_scholar.review import draft_slug
    body = _body()
    assert "`review-<draft-slug>-<folder date>`" in body
    example = f"review-{draft_slug(Path('faithfulness-draft.pdf'))}-2026-12-13"
    assert example == "review-faithfulness-draft-pdf-2026-12-13" and example in body
    assert "`review-2026-12-13`" not in body
    assert "`data.purpose_tag`" in body and "review folder's `outbound.jsonl`" in body
    integrity = _skill("integrity-scan")
    assert "`data.purpose_tag`" in integrity and "review folder's `outbound.jsonl`" in integrity


def test_k_is_per_source_and_the_searches_have_a_fixed_allowance_checked_against_the_budget():
    body = _body()
    assert "`-k` is **per source**" in body and "3 to 4 times `k`" in body
    assert "Quick mode runs at most **6** `sources search` calls" in body and "full mode at most **20**" in body
    step4 = body[body.index("## Step 4."):body.index("## Step 5.")]
    assert step4.index("brutal-scholar sources budget --json") < step4.index('brutal-scholar sources search "<phrasing>"')
    assert "scale the allowance down" in step4 and "--source arxiv --source crossref --source core" in step4
    assert "The search allowance, the OpenAlex searches left" in _template(body)


def test_a_paper_without_a_pdf_link_is_read_from_its_abstract():
    body = _body()
    assert "`NO_PDF_LINK`" in body and "landing page" in body
