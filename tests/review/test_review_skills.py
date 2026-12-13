"""The reviewer skills agree with each other on what the 2026-12-13 dry run showed they did not.

(tests/plugin checks what every skill must; this pins the reviewer's own decisions.)

1. Venue-rule failures that share one fix are one FATAL-as-submitted `venue rule` issue; venue-check.md
   is the authority on rule fails, whatever severity the panel gave a format item.
2. The issue classes are seven, the same wherever they are listed.
3. "Is this draft already published?" has one owner: prior-work-search lists the draft's versions,
   technical-audit raises one `eligibility` issue, and the gate is applied from that issue's severity.
4. salvage-plan's one final call may carry one open, decisive precondition.
5. The panel records each seat's model and marks a seat's stance on its own item; "independent" support
   excludes those, and the audit reads who raised what from the pooled sources.
"""
import re
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar"
SKILLS = PLUGIN / "skills"
AGENTS = PLUGIN / "agents"
CLASSES = ("bad science", "under-supported science", "incremental but sound", "scope mismatch",
           "presentation defect", "venue rule", "eligibility")


def _parts(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    front, body = text[4:].split("\n---\n", 1)
    return front, body


def _skill(name: str) -> str:
    return _parts(SKILLS / name / "SKILL.md")[1]


def _description(name: str) -> str:
    import yaml
    return yaml.safe_load(_parts(SKILLS / name / "SKILL.md")[0])["description"]


def _section(body: str, start: str, end: str | None = None) -> str:
    i = body.index(start)
    j = body.index(end, i + len(start)) if end else len(body)
    return body[i:j]


# --------------------------------------------------------------------------- 1. venue-rule failures


def test_venue_rule_fails_that_share_one_fix_are_one_fatal_as_submitted_issue():
    step3 = _section(_skill("technical-audit"), "## Step 3.", "## Step 4.")
    rules = step3[step3.index("**Venue rules.**"):]
    assert "share one fix" in rules and "one issue" in rules and "each failed rule" in rules
    assert "A different fix is a different issue" in rules
    assert "FATAL as submitted" in rules and "class `venue rule`" in rules
    assert "`venue-check.md` is the authority on rule fails" in rules
    assert "the panel judged the science, not the rule" in rules


def test_the_audit_says_the_personas_cannot_see_anonymity_fails_by_design():
    step4 = _section(_skill("technical-audit"), "## Step 4.", "## Step 5.")
    assert "read `anonymized.md`" in step4 and "cannot see" in step4 and "by design" in step4


def test_venue_check_gives_fails_with_one_cause_the_same_fix_and_rubric_one_gate():
    check = _skill("venue-check")
    assert "the same fix, word for word" in check
    gates = _section(_skill("rubric-build"), "## Step 4.", "## Step 5.")
    assert "one gate" in gates and "share one fix" in gates


# --------------------------------------------------------------------------- 2. the classes


def test_the_audit_lists_all_seven_classes_in_step_4_and_its_description():
    step4 = _section(_skill("technical-audit"), "## Step 4.", "## Step 5.")
    line = next(x for x in step4.splitlines() if x.startswith("- **class**"))
    for c in CLASSES:
        assert c in line, c
    assert "venue rule" in _description("technical-audit") and "eligibility" in _description("technical-audit")


def test_no_skill_or_agent_lists_the_classes_without_the_two_new_ones():
    """Any text that names the five old classes together must name the two new ones too."""
    files = list(SKILLS.glob("*/SKILL.md")) + list(AGENTS.glob("*.md"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        if "incremental but sound" in text and "presentation" in text and "scope mismatch" in text:
            assert "venue rule" in text and "eligibility" in text, path


# --------------------------------------------------------------------------- 3. one owner for "already published?"


def test_prior_work_search_lists_the_drafts_versions_and_never_as_overlaps():
    body = _skill("prior-work-search")
    step1b = _section(body, "## Step 1b.", "## Step 2.")
    assert "or when the user says" in step1b
    assert "never in the per-part table" in body and "never an overlap" in body
    assert "never trigger the identical-prior-result gate" in body
    template = re.search(r"```markdown\n(.*?)\n```", body, re.S).group(1)
    assert "## Versions of this draft found online" in template and "Note for technical-audit" in template
    assert "venue-check" not in template                 # it runs before novelty.md exists
    assert "technical-audit" in body and "`eligibility` issue" in body


def test_the_audit_owns_eligibility_with_three_outcomes():
    step3 = _section(_skill("technical-audit"), "## Step 3.", "## Step 4.")
    elig = step3[step3.index("**Eligibility"):step3.index("**Venue rules.**")]
    assert "Versions of this draft found online" in elig
    assert "`venue-brief.md`" in elig and "`venue-check.md`" in elig
    assert "dual-submission" in elig and "preprint" in elig
    assert "one `eligibility` issue" in elig
    assert "**FATAL**" in elig and "peer-reviewed venue" in elig and "permitted resubmission or extension" in elig
    assert "**UNCERTAIN**" in elig and "the check that would settle it" in elig
    assert "**No issue**" in elig and "only arXiv" in elig and "allows them" in elig


def test_the_already_published_gate_is_applied_only_from_the_eligibility_issue():
    rubric = _section(_skill("rubric-build"), "## Step 4.", "## Step 5.")
    score = _section(_skill("score-and-verdict"), "## Step 3.", "## Step 4.")
    for text in (rubric, score):
        assert "already-published version of this work" in text
        assert "`eligibility` issue" in text and "`issues.md`" in text
        assert "only from" in text and "severity" in text
        assert "UNCERTAIN" in text and "not a cap" in text
    assert "score-and-verdict" in rubric
    for name in ("rubric-build", "score-and-verdict"):
        assert "venue-check`'s question" not in _skill(name) and "through a `venue-check.md` failure" not in _skill(name)


# --------------------------------------------------------------------------- 4. the final call


def test_the_final_call_is_one_call_with_at_most_one_decisive_precondition():
    salvage = _skill("salvage-plan")
    final = salvage[salvage.index("## Final call"):]
    assert "provided <precondition>" in final and "still exactly one call" in final.lower()
    assert "UNCERTAIN" in final and "eligibility" in final
    assert "precondition" in _section(_skill("brutal-paper-review"), "## Step 5.", "## Rerunning")


# --------------------------------------------------------------------------- 5. the panel records


def test_round_1_records_each_seat_with_the_model_it_ran_on():
    panel = _skill("persona-panel")
    r1 = panel[panel.index("Write `panel-round1.json`"):panel.index("### Round 2")]
    assert '"seats": [{"name": "<name>", "model": "<the model it ran on>", "dispatched_as": "<subagent type>",' in r1
    assert '"seats": ["<names that answered>"],\n  "absent"' not in r1


def test_round_2_marks_a_seats_stance_on_its_own_item_and_the_ruling_counts_independent_support():
    panel = _skill("persona-panel")
    r2 = panel[panel.index("### Round 2"):panel.index("## Mode propose")]
    assert '"own": true' in r2 and "`sources`" in r2
    assert "(<i> independent)" in r2 or "independent" in r2
    _, chair = _parts(AGENTS / "area-chair.md")
    rule = chair[chair.index("## Rule"):chair.index("## Explain")]
    assert "`own`" in rule and "<i> independent support, <o> own support, <c> challenge" in rule
    assert "adds no corroboration" in rule and "never the two together" in rule


def test_the_audit_reads_who_raised_what_from_the_pooled_sources_and_models_from_seats():
    audit = _skill("technical-audit")
    step4 = _section(audit, "## Step 4.", "## Step 5.")
    assert "`panel-round1.json`" in step4 and "pooled `sources`" in step4 and "not from the ruling's counts" in step4
    assert "i independent support, o own support, c challenge" in step4 and '"own": true' in step4
    panel = _section(audit, "## Panel", "## Head-to-head with accepted papers")
    assert "`seats`" in panel and "model" in panel


# --------------------------------------------------------------------------- items 6 and 9


def test_the_audit_names_the_panel_flag_not_a_bare_word():
    step2 = _section(_skill("technical-audit"), "## Step 2.", "## Step 3.")
    assert "brutal-scholar persona panel --panel review --json" in step2
    assert not re.search(r"persona panel review", _skill("technical-audit"))


def test_the_head_to_head_says_what_to_do_when_a_lead_has_no_abstract():
    step5 = _section(_skill("technical-audit"), "## Step 5.", "## Step 6.")
    assert "`abstract` is null" in step5
    assert "brutal-scholar sources get <DOI or arXiv ID> --purpose <review tag> --json" in step5
    assert "at most 5" in step5 and "embargo" in step5.lower()
    assert "title and venue" in step5 and "`## Limits`" in step5


@pytest.mark.parametrize("name", ["technical-audit", "persona-panel", "rubric-build", "score-and-verdict",
                                  "salvage-plan", "prior-work-search", "venue-check"])
def test_the_touched_skills_stay_short(name):
    assert len((SKILLS / name / "SKILL.md").read_text(encoding="utf-8").splitlines()) < 500


def test_the_voting_personas_never_count_the_drafts_own_version_as_prior_work():
    for path in sorted(AGENTS.glob("*.md")):
        if path.stem == "area-chair":
            continue
        severity = _section(_parts(path)[1], "## Severity", "## Evidence rule")
        assert "already published in substance by other authors" in severity, path.stem
        assert "is not prior work" in severity and "lead reviewer's call" in severity, path.stem
