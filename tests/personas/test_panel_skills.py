"""The panel skills follow the interface the dry run of 2026-12-13 called for (persona-panel,
idea-tournament, persona-forge and the part of technical-audit that names how seats answer).

- Each seat writes its answer to a file the caller names; the caller checks the file with
  `persona check`, never the message; one retry with the exact error; rejections are recorded.
- Seats never search; the caller hands them files; the data folder only when they must read it.
- Fallback to a general-purpose subagent when the plugin's agents are not available, recorded.
- Recusal: proposers never judge their own candidate; a reviser sits out the round on its revision.
- The tournament's pair winner is the command's, from the criteria; even splits go to the chair.
- The cost of a panel in subagent calls is documented and recorded.
"""
import re
from pathlib import Path

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar"
SKILLS = PLUGIN / "skills"
AGENTS = PLUGIN / "agents"


def body(name):
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    return text[4:].split("\n---\n", 1)[1]


def section(text, start, end=None):
    i = text.index(start)
    return text[i:text.index(end, i + len(start))] if end else text[i:]


PANEL = body("persona-panel")


def test_a_seat_writes_its_answer_to_a_named_file_and_the_file_is_what_counts():
    step2 = section(PANEL, "## Step 2.", "## Step 3.")
    assert "writes its answer to a file you name: `<folder>/panel/<step>/<name>.json`" in step2
    assert "Answer file: <full path>" in step2
    step3 = section(PANEL, "## Step 3.", "## Mode audit")
    assert "Read the answer from the file, never from the seat's message" in step3
    assert "brutal-scholar persona check <answer file> --task review-round-1 --json" in step3


def test_the_check_has_content_rules_one_retry_and_a_record_of_what_it_rejects():
    step3 = section(PANEL, "## Step 3.", "## Mode audit")
    for rule in ("`location`, `claim`, `finding`, `severity`, `evidence` and `fix`",
                 "`FATAL`, `MAJOR`, `MINOR` or `UNCERTAIN`", "evidence that is not empty"):
        assert rule in step3, rule
    assert "**once** more" in step3 and "`Check: <data.retry>`" in step3
    assert "under `retries`" in step3 and "under `rejected`" in step3
    assert "Never drop an element without recording it" in step3
    r1 = section(PANEL, "Write `panel-round1.json`", "### Round 2")
    for key in ('"retries":', '"rejected":', '"calls":', '"fallback":', '"recused":', '"not_read":'):
        assert key in r1, key


def test_seats_never_search_and_see_the_data_folder_only_when_they_must():
    inputs = section(PANEL, "## What the caller gives you", "## When the command fails")
    assert "Seats never search either way" in inputs and "A seat never searches" in inputs
    assert "Otherwise seats are not told where it is" in inputs
    prompt = section(PANEL, "The prompt, filled in:", "## Step 3.")
    assert "Embargo:" not in prompt.split("```")[1]
    assert "Data folder: <path> (read only <what>)" in prompt and "only when the caller said" in prompt
    assert "brutal-scholar sources" not in PANEL


def test_the_fallback_is_a_general_purpose_subagent_on_the_seats_model_and_is_recorded():
    step2 = section(PANEL, "## Step 2.", "## Step 3.")
    fallback = step2[step2.index("**Fallback.**"):]
    assert "`brutal-scholar:<name>` is not available" in fallback
    assert "`general-purpose`, on the seat's `model`" in fallback and "`data.body`" in fallback
    assert '"fallback":' in fallback and "`dispatched_as`" in fallback


def test_recusal_in_the_forge_and_the_tournament():
    assert "--recuse <name>=<why>" in PANEL and "The area chair is never recused" in PANEL
    judge = section(PANEL, "## Mode judge", "## Report back")
    assert "not recused from (its name is not in the pair's `recused`)" in judge
    tour = body("idea-tournament")
    assert '"proposed_by": ["mathematician", "cross-pollinator"]' in tour
    assert "A proposer never judges a pair with its own candidate in it" in tour
    _, chair = (AGENTS / "area-chair.md").read_text(encoding="utf-8")[4:].split("\n---\n", 1)
    assert "You never write or revise a candidate" in chair


def test_the_command_decides_each_pair_and_the_chair_only_rules_even_splits():
    tour = body("idea-tournament")
    criteria = section(tour, "## The five criteria", "## Step 1.")
    assert "Judges name no overall winner" in criteria
    assert "per criterion the judges' majority wins (an even split is a tie), then the candidate that won more " \
           "criteria wins the pair" in criteria
    step5 = section(tour, "## Step 5.", "## Step 6.")
    assert '"winner"' not in step5.split("<<'JSON'")[1].split("JSON")[0]
    assert "brutal-scholar tournament rule <idea folder> --from <the chair's answer file> --json" in step5
    assert "the area chair decides" not in tour and "majority verdict wins" not in tour
    judge = section(PANEL, "## Mode judge", "## Report back")
    assert "brutal-scholar tournament rule <dir> --from <the chair's answer file> --json" in judge
    assert "Elo scores the share of votes" not in PANEL and "a pair's winner is the majority" not in PANEL


def test_the_ruling_is_checked_in_its_fixed_form():
    ruling = section(PANEL, "### Ruling", "## Mode propose")
    assert "--task rule" in ruling
    assert '"<i> independent support, <o> own support, <c> challenge"' in ruling
    for word in ("`stands`", "`upheld`", "`downgraded`", "`upgraded`", "`dismissed`"):
        assert word in ruling
    assert "` (narrowed)` or ` (sub-point withdrawn)`" in ruling


def test_every_file_the_panel_writes_is_set_aside_by_idea_redo():
    """`idea set --redo` sets an idea stage's working files aside by name: panel, panel-*, round-*, seat-*, seats."""
    import fnmatch
    names = set(re.findall(r"<folder>/([a-z0-9<>-]+)[/.]", PANEL)) | set(re.findall(r"`(panel-[a-z0-9]+\.[a-z]+)`", PANEL))
    names |= set(re.findall(r"`(round-<N>-judgments\.json)`", PANEL))
    assert names and "/answers/" not in PANEL
    for name in names:
        assert any(fnmatch.fnmatchcase(name, p) for p in ("panel", "panel-*", "round-*", "seat-*", "seats")), name
    assert "--redo <stage>" in PANEL
    tour = body("idea-tournament")
    assert "seats' answer files go in its `panel/` folder" in tour and "<idea folder>/tournament/" not in tour


def test_the_cost_of_a_panel_is_documented_and_reported():
    cost = section(PANEL, "## Models and cost", "## Step 1.")
    assert "2n + 2: n in round 1, the chair's pool, n in round 2, the chair's ruling" in cost
    assert "one per call" in cost and "Count every call" in cost
    assert "brutal-scholar idea calls <id> <stage> <n> --model <model> --json" in cost
    report = section(PANEL, "## Report back")
    assert "the subagent calls: first tries, retries and the total" in report


def test_the_model_table_matches_the_agent_files():
    cost = section(PANEL, "## Models and cost", "## Step 1.")
    rows = dict(re.findall(r"(?m)^\| ([a-z0-9-]+) \| (opus|sonnet|haiku|inherit) \|", cost))
    files = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")[4:].split("\n---\n", 1)[0])["model"]
             for p in AGENTS.glob("*.md")}
    assert rows == files


def test_persona_forge_writes_seats_that_run_nothing():
    forge = body("persona-forge")
    assert "tools: Read, Grep, Glob, Write" in forge and "Bash" not in forge
    assert '"Tools and files"' in forge and '"Commands"' not in forge


def test_technical_audit_reads_the_panel_record_of_the_new_interface():
    audit = body("technical-audit")
    assert "i independent support, o own support, c challenge" in audit
    panel = section(audit, "## Panel", "## Head-to-head with accepted papers")
    for word in ("recused", "`fallback`", "retries", "rejected", "`not_read`", "`calls`"):
        assert word in panel, word
    assert "The seats run no search" in audit and "personas use the library only" not in audit


@pytest.mark.parametrize("name", ["persona-panel", "idea-tournament", "persona-forge", "technical-audit"])
def test_the_panel_skills_stay_short(name):
    assert len((SKILLS / name / "SKILL.md").read_text(encoding="utf-8").splitlines()) < 500


# -- the forge's cost, decided 2026-12-13 (ADR 0009): re-check rounds and accepted limitations -------------------

CRITIQUE_SEATS = ("reviewer-2", "historian", "mathematician", "empiricist")


def agent_body(name):
    return (AGENTS / f"{name}.md").read_text(encoding="utf-8")[4:].split("\n---\n", 1)[1]


def test_a_re_check_seats_the_open_items_sources_and_reviewer_2_and_costs_less():
    recheck = section(PANEL, "### Re-check", "## Mode propose")
    assert "each persona among the sources of an item open after the round before, which is that ruling's " \
           "`data.reseat`, and `reviewer-2` always" in recheck
    assert "`<folder>/panel/recheck/<name>-open.json` (`[]` when it has none)" in recheck
    assert "the revised candidate, the round before's `revision.md` and `panel-ruling.md`, and the prior-work files" \
        in recheck
    assert "--skip <name>=<why>` for every other voting seat" in recheck
    assert "Dispatch each named seat once, whatever its roles, with `Task: ideas recheck`" in recheck
    assert "`--task ideas-recheck`" in recheck and "an open item it leaves out counts as answered" in recheck
    assert "any new `FATAL` or `MAJOR` item the revision created within its lens" in recheck
    assert "Run it among the seats that answered the re-check, when at least two did" in recheck
    assert '"stances": {}` and `"skipped": "round 2 needs two seats"`' in recheck
    assert '"0 independent support, 0 own support, 0 challenge"' in recheck
    assert "First tries: 2k + 2 for k seats, at least two; 3 for one seat" in recheck
    who = section(PANEL, "Who works in each mode:", "If a mode needs a role")
    assert "| `critique`, re-check | the seats the caller names (a forge's rounds 2 to 5) | `ideas recheck`" in who
    step3 = section(PANEL, "## Step 3.", "## Mode audit")
    assert "`ideas-recheck`" in step3 and "`--candidate <the round's candidate.md>`" in step3


def test_the_costs_keep_the_dry_run_fact_and_add_what_the_re_check_costs():
    cost = section(PANEL, "## Models and cost", "## Step 1.")
    assert "| `critique`, re-check | 2k + 2 for k re-seated seats (one call each, whatever its roles); 3 for one " \
           "seat, which skips round 2 | one per call |" in cost
    assert "The dry run of 2026-12-13 made 150 such calls over 15 rounds, plus 8 retries" in cost
    assert "A re-check costs 3 with Reviewer 2 alone, 6 with one more seat and 8 with two more" in cost
    assert "3 x (10 + 4 x 6) = 102 first tries instead of 150" in cost
    assert 3 * (10 + 4 * (2 * 2 + 2)) == 102 and 2 * 1 + 2 + 2 * 2 == 8 and 3 * 5 == 15     # the arithmetic holds
    assert "never a round past the run's subagent cap" in cost


def test_only_a_forge_ruling_accepts_a_major_item_as_a_stated_limitation():
    ruling = section(PANEL, "### Ruling", "### Re-check")
    accepted = section(ruling, "**Accepted limitations, in a forge ruling only.**", "If the chair fails twice")
    for condition in ("the candidate's `## Limitations` section states it",
                      "it narrows the candidate's scope rather than breaking its core claim (it does not say that prior "
                      "work already answers the question, that the claim cannot be shown false, that the data it needs "
                      "does not exist, or that the minimal experiment cannot be run)",
                      "the hypotheses claim nothing beyond it", "Never a `FATAL` item, never a dismissed one",
                      "keeps its severity and its ruling word in the Items table",
                      "a section `## Accepted limitations`, after Disputes",
                      '`- P03: "<the whole limitation, quoted exactly from the candidate\'s Limitations section>" - <why '
                      'it narrows rather than breaks>`, or `None.`',
                      "a quote that is one whole limitation of the candidate's `## Limitations` section, word for word "
                      "(one list item, whose wrapped lines count as one; a trailing period aside), never a part of one",
                      "only a forge ruling may accept limitations"):
        assert condition in accepted, condition
    for key in ("`data.open`", "`data.accepted`", "`data.reseat`"):
        assert key in ruling, key
    assert "in a forge round, add `--candidate <the round's candidate.md>`" in ruling


def test_the_chair_accepts_limitations_by_the_same_conditions_and_lists_them_after_disputes():
    chair = agent_body("area-chair")
    rule = section(chair, "## Rule", "## Split pairs")
    accepted = section(rule, "**Accepted limitations, in a forge ruling only.**", "Write the whole of")
    for condition in ("the candidate's `## Limitations` section states it;",
                      "it narrows the candidate's scope rather than breaking its core claim: it does not say that prior "
                      "work already answers the question, that the claim cannot be shown false, that the data it needs "
                      "does not exist, or that the minimal experiment cannot be run;",
                      "the hypotheses claim nothing beyond it.",
                      "Never accept a `FATAL` item or a dismissed one, and accept nothing when your prompt gives no "
                      "candidate", "keeps its severity and its ruling word in the Items table",
                      "with the whole limitation, quoted exactly: one list item of the candidate's Limitations "
                      "section, word for word, never a part of one or two joined"):
        assert condition in accepted, condition
    layout = rule[rule.index("```markdown"):]
    headings = re.findall(r"(?m)^## (.+)$", layout)
    assert headings[headings.index("Disputes") + 1] == "Accepted limitations"
    assert headings.index("Accepted limitations") < headings.index("Dismissed")
    assert '- P03: "<the whole limitation, quoted exactly from the candidate\'s Limitations section>" - <why it ' \
           'narrows rather than breaks>' in layout
    assert "exact quote from" not in PANEL + chair
    assert "skips round 2: its `panel-round2.json` holds no stances, and `skipped` says why" in rule


@pytest.mark.parametrize("name", CRITIQUE_SEATS)
def test_each_critique_seat_knows_the_re_check(name):
    text = agent_body(name)
    recheck = section(text, "## Re-check", "## Severity")
    assert "`Task: ideas recheck`, in a question forge's rounds 2 to 5" in recheck
    assert "the round before's `revision.md` and `panel-ruling.md`, your open items" in recheck
    assert "an item you leave out counts as answered" in recheck
    assert "begin its `finding` with `Still open (<id>):`" in recheck
    assert "Add any new `FATAL` or `MAJOR` issue the revision created within your lens, and nothing else new" in recheck
    assert "under `## Limitations` is not answered by that alone" in recheck
    assert "The area chair decides whether to accept it" in recheck
    assert "when at least two seats re-check" in recheck
    assert text.index("## On the idea panel") < text.index("## Re-check") < text.index("## Severity")
    if name == "reviewer-2":
        assert "You sit every re-check, as fresh eyes on the revision" in recheck


def test_seats_outside_the_critique_panel_have_no_re_check():
    for path in AGENTS.glob("*.md"):
        if path.stem not in CRITIQUE_SEATS:
            assert "## Re-check" not in path.read_text(encoding="utf-8"), path.stem
