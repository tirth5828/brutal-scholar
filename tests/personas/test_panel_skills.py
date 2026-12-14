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
