"""The idea path's skills against each other and against the command (fixes from the second dry run, 12/13).

The run counted every refs and cites call as a whole OpenAlex search, stopped lit-review at 37 searches
left because the pipeline's gate (30) and lit-review's own (40) disagreed, revised forge candidates whose
search came a round late, and left the brief without the run's subagent calls.
"""
import re
from pathlib import Path

from brutal_scholar import http as bs_http

SKILLS = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills"
OWNED = ("idea-pipeline", "question-forge", "lit-review", "prior-work-search", "idea-brief", "idea-intake",
         "idea-capture", "idea-manage", "idea-runner")


def _skill(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def _between(text, start, end=None):
    i = text.index(start)
    j = text.index(end, i + len(start)) if end else len(text)
    return text[i:j]


def _section(text, heading):
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:end if end > 0 else len(text)]


def _budget():
    return _between(_skill("idea-pipeline"), "### Budget the source searches", "### Pause rather")


# -- 1. counting the way the command counts ----------------------------------------------------------------
def test_the_cli_charges_a_reference_query_a_tenth_of_a_search():
    assert bs_http.OPENALEX_FILTER_USD / bs_http.OPENALEX_SEARCH_USD == 0.1


def test_the_pipeline_counts_refs_and_cites_as_a_tenth_and_get_and_fetch_as_nothing():
    budget = _budget()
    assert "counts as one source search" not in budget
    assert "`sources refs` and `sources cites` spend 0.1 of a search each" in budget
    assert "`sources get` and `sources fetch` spend nothing" in budget
    assert "--source arxiv --source crossref --source core` spends none" in budget
    allowance = _between(budget, "**The allowance**", "**Before the prior-work stage**")
    assert "`refs`, `cites`, `get` and `fetch` calls are not counted against the allowance" in allowance


def test_every_skill_counts_a_search_the_way_the_pipeline_does():
    pws = _section(_skill("prior-work-search"), "## Step 4.")
    assert "`refs` and `cites` spend 0.1 of a search each" in pws
    assert "`get` and `fetch` spend none" in pws
    forge = _between(_skill("question-forge"), "### The forge's searches", "### Resume")
    assert "`refs` and `cites` spend a tenth of one each" in forge and "`get` and `fetch` spend none" in forge
    step0 = _section(_skill("lit-review"), "## Step 0.")
    assert "`sources get` and `sources fetch` spend none" in step0
    for name in OWNED:
        assert not re.search(r"(?i)(refs|cites)[^.\n]*counts? as one", _skill(name)), name


def test_every_budget_field_a_skill_names_is_one_the_command_returns(cli):
    code, out = cli("sources", "budget")                  # sends nothing
    assert code == 0, out
    report = out["data"]["openalex"]
    row = next(r for r in out["data"]["sources"] if r["source"] == "openalex")
    assert row["daily_searches_left"] == report["searches_left"]
    named = set()
    for name in OWNED:
        named |= set(re.findall(r"data\.openalex\.([a-z_]+)", _skill(name)))
        if "daily_searches_left" in _skill(name):
            assert "daily_searches_left" in row
    assert named >= {"searches_left", "remaining_usd", "search_units_used", "requests", "daily_cap"}
    assert named <= set(report), named - set(report)


def test_remaining_usd_is_explained_once():
    said = [name for name in OWNED if "remaining_usd" in _skill(name)]
    assert said == ["idea-pipeline"]
    budget = _budget()
    assert budget.count("remaining_usd") >= 2 and "Read `searches_left`" in budget


def test_no_skill_counts_openalex_in_requests():
    for name in OWNED:
        text = _skill(name).replace("`data.openalex.requests`", "")
        assert not re.search(r"OpenAlex requests|requests left", text), name


def test_the_allowance_is_sources_search_calls_and_the_reserve_is_ten():
    budget = _budget()
    assert re.search(r"\| quick \| at most 6 \|", budget) and re.search(r"\| full \| at most 20 \|", budget)
    assert "Every stage leaves 10 OpenAlex searches for other work" in budget
    assert "scale the allowance down to `searches_left` minus 10" in budget
    pws = _section(_skill("prior-work-search"), "## Step 4.")
    assert "It counts every `sources search` call, whatever sources it asks" in pws
    assert "Leave 10 of them for other work" in pws


# -- 2. one gate for lit-review, kept in lit-review ---------------------------------------------------------
def test_lit_review_keeps_the_one_gate_and_it_follows_from_what_the_review_spends():
    step0 = _section(_skill("lit-review"), "## Step 0.")
    gates = set(re.findall(r"(\d+) OpenAlex searches left", step0))
    assert gates == {"30"}, gates
    cap = int(re.search(r"at most (\d+) `sources search` calls", step0).group(1))
    themes, queries = 6, 3
    assert themes * queries <= cap == 20
    reserve = int(re.search(r"Every stage leaves (\d+) OpenAlex searches", _budget()).group(1))
    assert cap + reserve == 30
    assert not re.search(r"\b40 OpenAlex|below 40|than 40", _skill("lit-review"))
    assert "This gate is kept here and nowhere else" in step0


def test_the_pipeline_cites_the_lit_review_gate_instead_of_a_number():
    budget = _budget()
    assert "(`brutal-scholar:lit-review`, Step 0)" in budget
    assert not re.search(r"below (30|40)", budget)
    assert "never check another number for them here" in budget
    assert "lit-review" not in _between(budget, "**Before the prior-work stage**", "**The tournament**")


def test_a_stage_that_pauses_for_the_budget_is_not_rerun_or_checkpointed():
    pipeline = _skill("idea-pipeline")
    step2 = _section(pipeline, "## Step 2.")
    assert "If the stage paused for the source budget, that is expected: do not run it again" in step2
    assert "Do not checkpoint it and do not run it again" in _budget()
    assert "lit-review paused: <N> OpenAlex searches left, gate 30" in _skill("lit-review")
    assert "forge paused: <N> OpenAlex searches left, gate <G>" in _skill("question-forge")


# -- 3. the forge's rounds ------------------------------------------------------------------------------
def _round_steps():
    step2 = _section(_skill("question-forge"), "## Step 2.")
    return re.findall(r"(?m)^(\d+)\. \*\*([^*]+)\.\*\*", step2)


def test_every_forge_round_lists_all_six_steps_in_order():
    assert _round_steps() == [("1", "Attack"), ("2", "Testability"), ("3", "Rule"), ("4", "Stop or go on"),
                              ("5", "Revise"), ("6", "Search the revision")]
    step2 = _section(_skill("question-forge"), "## Step 2.")
    assert "attack, testability, rule, stop or go on, revise, search" in step2
    assert "The next round then attacks the revision together with its own fresh search" in step2


def test_the_forge_names_each_revision_file_and_its_reviser():
    step2 = _section(_skill("question-forge"), "## Step 2.")
    revise = step2[step2.index("5. **Revise.**"):step2.index("6. **Search the revision.**")]
    assert revise.startswith("5. **Revise.** You rewrite the candidate")
    assert "`forge/<cN>-r<R+1>/candidate.md`" in revise and "`forge/<cN>-r<R>/revision.md`" in revise
    search = step2[step2.index("6. **Search the revision.**"):]
    assert "input file `forge/<cN>-r<R+1>/candidate.md`" in search
    assert "output file `forge/<cN>-r<R+1>/prior-work.md`" in search
    assert "You, the caller (Claude running this stage)" in _skill("question-forge")


def test_the_forge_keeps_its_stopping_rule_top_three_five_rounds_and_seats():
    forge = _skill("question-forge")
    step2 = _section(forge, "## Step 2.")
    # The finish line of 2026-12-13: nothing open, a MAJOR issue may be accepted as a stated limitation (ADR 0009).
    assert "leaves nothing open (no FATAL issue; every MAJOR issue answered, or accepted as a stated limitation" in step2
    assert "names the closest work and how the candidate differs" in step2
    assert "no FATAL or MAJOR issue" not in step2          # the old line, which no candidate reached in 5 rounds
    assert "run up to 5 rounds" in step2 and "Take the first three candidates" in forge
    for seat in ("`reviewer-2`", "`historian`", "`mathematician`", "`empiricist`", "`area-chair`"):
        assert seat in step2, seat


def test_the_forge_has_a_search_allowance_per_mode_within_the_pipelines():
    forge = _between(_skill("question-forge"), "### The forge's searches", "### Resume")
    assert "| each revision's search (step 6) | quick | at most 6 | 16 |" in forge
    assert "| the final check on a defensible candidate | full | at most 20 | 30 |" in forge
    budget = _budget()
    assert "| quick | at most 6 |" in budget and "| full | at most 20 |" in budget
    assert "The gate is the allowance plus the 10 searches every stage leaves for other work" in forge


def test_the_best_candidate_so_far_has_a_tie_break():
    step3 = _section(_skill("question-forge"), "## Step 3.")
    best = step3[step3.index("**best candidate so far**"):]
    order = [best.index(s) for s in ("fewest open FATAL", "fewest open MAJOR", "ranked highest in the tournament")]
    assert order == sorted(order)


def test_the_idea_skills_use_the_six_key_issue_schema_and_seats_never_search():
    forge = _skill("question-forge")
    assert "`location`, `claim`, `finding`, `severity`, `evidence` and `fix`" in forge
    assert "Seats never run a `sources` command" in forge
    assert "writes its JSON list of issues to the file" in forge
    for name in OWNED:
        assert "claim_or_location" not in _skill(name), name


# -- 4. prior-work-search ---------------------------------------------------------------------------------
def test_prior_work_search_takes_the_file_the_caller_names():
    pws = _skill("prior-work-search")
    callers = _section(pws, "## What the caller gives")
    assert "The caller names the file to search for and the file to write" in callers
    assert "`forge/<cN>-r<R>/candidate.md`" in callers and "`claims-ledger.md`" in callers
    assert "`intake.md` in the idea folder" in callers
    step1 = _section(pws, "## Step 1.")
    assert "Read the input file the caller named" in step1 and "Read `intake.md`." not in step1


def test_prior_work_search_defines_three_reading_levels():
    pws = _skill("prior-work-search")
    assert "## Step 7. Read the closest papers in full" not in pws
    step7 = _section(pws, "## Step 7.")
    for level in ("**read in full**", "**read in part**", "**abstract only**"):
        assert level in step7
    papers = _between(pws, "## Papers read", "## Limits of this search")
    assert "read in full (" in papers and "read in part (" in papers and "abstract only (" in papers
    assert "read in part with the matching passage in the part read" in _section(pws, "## Step 8.")


def test_prior_work_search_finds_an_identifier_before_get_or_fetch():
    step6 = _section(_skill("prior-work-search"), "## Step 6.")
    assert "`refs`, `cites`, `get` and `fetch` take an identifier, never a title" in step6
    assert "take the identifier from the `ids` of the result" in step6
    lit = _skill("lit-review")
    assert "It takes an identifier, never a title" in lit


# -- 7. subagent calls, recorded and reported ---------------------------------------------------------------
def test_the_pipeline_records_each_stages_subagent_calls():
    step2 = _section(_skill("idea-pipeline"), "## Step 2.")
    record = step2[step2.index("3. Record the subagent calls"):step2.index("4. Checkpoint the stage")]
    assert "brutal-scholar idea calls <id> <stage> <count> --model <model> --json" in record
    assert "retries and failed answers included" in record and "paused" in record


def test_the_forge_records_its_own_calls_after_every_round_and_the_pipeline_does_not_again():
    """The command moved from Step 5 (the forge run alone) into every dispatch batch of a round, so the subagent
    cap sees the calls and a stop loses at most one batch (coordinator review, 12/13: once a round was too wide)."""
    forge = _skill("question-forge")
    cap = _between(forge, "### Watch the subagent cap", "### The forge's searches")
    record = _between(cap, "**Record after every dispatch batch.**", "**Check before every round.**")
    assert "the seats of round 1 or of the re-check, the area chair's pool, the seats of round 2 (when it runs), " \
           "the area chair's ruling" in record
    assert "As soon as a batch and its retries are done, record its subagent calls" in record
    assert "brutal-scholar idea calls <id> forge <count> --model <model> --json" in record
    assert "once per model, whether the pipeline or the user runs the forge, so the cap sees them" in record
    assert "a stop leaves unrecorded at most the batch it cut short" in record
    assert "Record each batch once: the pipeline does not record the forge's calls again" in record
    assert "**Record after every round.**" not in cap and "When a round's ruling is in, record" not in forge
    assert "recorded batch by batch while the panel runs" in _section(forge, "## Step 2.")
    resume = _between(forge, "### Resume a stopped run", "## Step 3.")
    assert "Calls are recorded batch by batch" in resume
    assert "never records a finished batch a second time" in resume
    assert "after each dispatch batch" in _section(_skill("persona-panel"), "## Models and cost")
    step5 = _section(forge, "## Step 5.")
    assert "never record them again here" in step5 and "idea calls" not in step5
    pipeline = _section(_skill("idea-pipeline"), "## Step 2.")
    record = pipeline[pipeline.index("3. Record the subagent calls"):pipeline.index("4. Checkpoint the stage")]
    assert "The forge records its own calls as it goes, after every dispatch batch of a round" in record
    assert "do not record them again for the forge" in record
    assert "Record its subagent calls (step 3 above; the forge has recorded its own)" in _budget()


def test_the_brief_reports_the_runs_subagent_calls_in_its_limits():
    brief = _skill("idea-brief")
    template = brief[brief.index("# Brief: <id>"):brief.index("The brief is read in one sitting")]
    headings = re.findall(r"(?m)^## (.+)$", template)
    assert "Limits of this run" in headings
    limits = _between(template, "## Limits of this run", "## Files")
    assert "Subagent calls" in limits and "calls_total" in limits
    assert "`data.calls_total`" in _section(brief, "## Step 1.")


# -- 8. the third dry run (12/14): the cache, the hops, the brief's length and cost, first authors -----------
def test_lit_review_counts_every_search_call_cached_or_not_and_says_so_once():
    lit = _skill("lit-review")
    step0 = _section(lit, "## Step 0.")
    assert "Count every `sources search` call, even one answered from the cache" in step0
    assert "the command does not say when an answer was cached" in step0
    assert lit.count("from the cache") == 1


def test_prior_work_search_does_not_count_hops_against_the_allowance():
    pws = _skill("prior-work-search")
    step6 = _section(pws, "## Step 6.")
    assert "Citation hops are not `sources search` calls: they do not count against the allowance" in step6
    limits = _between(pws, "## Limits of this search", "Keep the parts' wording short")
    assert "citation hops are listed under \"Searches run\" but not counted" in limits
    for m in re.finditer(r"against the allowance", pws):
        before = pws[max(0, m.start() - 60):m.start()]
        assert re.search(r"not count(ed)?\s*$|one call\s*$|`sources search` calls sent\s*$", before), before
    assert "`refs`, `cites`, `get` and `fetch` calls are not counted against the allowance" in _budget()


def _brief_template():
    brief = _skill("idea-brief")
    return brief, brief[brief.index("# Brief: <id>"):brief.index("```", brief.index("# Brief: <id>"))]


def test_the_brief_gives_each_section_a_length_instead_of_one_page():
    brief, template = _brief_template()
    assert "about one page" not in brief and "the one page" not in brief
    headings = re.findall(r"(?m)^## (.+)$", template)
    lengths = _between(brief, "| Section | Length |", "\n\n")
    rows = re.findall(r"(?m)^\| ([^|]+?) \| ([^|]+?) \|$", lengths)
    assert [name for name, _ in rows[1:]] == headings
    assert all(length.strip() for _, length in rows[1:])


def test_the_brief_keeps_long_assumption_lists_in_the_stage_files():
    brief, template = _brief_template()
    assumptions = template[template.index("## Assumptions"):]
    assert "the reading chosen at intake" in assumptions
    assert "the Assumptions section of each stage's file" in assumptions
    assert "every assumption the stages recorded" not in brief


def test_the_brief_says_which_stages_had_no_calls_recorded_never_zero_cost():
    brief, template = _brief_template()
    limits = _between(template, "## Limits of this run", "## Files")
    assert "not recorded for: <stages>" in limits
    assert 'say "none recorded" when the total is 0' not in brief
    rule = _between(brief, "**Calls not recorded.**", "\n\n")
    for name in ("`data.stages`", "`data.calls_total.by_stage`", "tournament", "forge", "not recorded for:"):
        assert name in rule, name
    assert "never as 0" in rule
    record = _section(_skill("idea-pipeline"), "## Step 2.")
    record = record[record.index("3. Record the subagent calls"):record.index("4. Checkpoint the stage")]
    assert "not recorded for:" in record and "never as 0" in record


def test_the_fields_the_calls_rule_reads_are_what_idea_show_returns(cli, new_idea):
    out = cli("idea", "show", new_idea())[1]["data"]
    assert isinstance(out["stages"], dict) and "by_stage" in out["calls_total"]


def test_the_forge_and_the_review_name_a_paper_by_its_records_first_author():
    for name in ("question-forge", "lit-review"):
        text = _skill(name)
        assert "by the first author its record lists" in text, name
        assert "never a later author" in text, name


def test_the_skills_read_a_resting_source_the_way_the_command_reports_it():
    """A source resting after server errors or a rate limit is deferred at once with the time left; a
    search sent before then cannot reach it, so a call spent retrying it alone is wasted (the dry run
    spent 3 of lit-review's 20 that way)."""
    from brutal_scholar.http import HttpResponse
    from brutal_scholar.sources import answer
    said = answer(HttpResponse(status=0, error="cooling-off: api.openalex.org server error, 240 s left"), "openalex")
    assert said.reason == "source resting (server error, 240 s left)"
    for name, where in (("lit-review", "## Step 2."), ("prior-work-search", "## Step 4.")):
        text = _section(_skill(name), where)
        assert "`source resting (server error, 240 s left)`" in text, name
        assert "never spend a call retrying it alone before then" in text, name


# -- 9. the forge's cost, decided 2026-12-13 (ADR 0009): re-check rounds, accepted limitations, a per-run cap -----
# The dry run's forge made 150 of the run's 212 subagent calls (plus 8 retries), and no candidate became
# defensible in 5 rounds. Later rounds now re-check with fewer seats, a MAJOR issue may be accepted as a stated
# limitation, and the forge stops before a round that would take the run past its subagent cap.
def _forge_part(start, end=None):
    return _between(_skill("question-forge"), start, end)


def test_the_forge_runs_breadth_first_and_resumes_that_way():
    step2 = _section(_skill("question-forge"), "## Step 2.")
    assert "Forge **breadth-first**: round 1 of each candidate in tournament order, then round 2 of each candidate " \
           "still open, and so on" in step2
    assert "Round R+1 of this candidate comes in its turn, after round R of the candidates behind it" in step2
    resume = _forge_part("### Resume a stopped run", "## Step 3.")
    assert "breadth-first" in resume and "candidates in tournament order" in resume
    assert "candidate by candidate" not in resume
    assert "Take the first three candidates" in _skill("question-forge")      # still three, still 5 rounds
    assert "Each candidate can run up to 5 rounds" in step2


def test_the_forge_checks_the_cap_before_every_round_with_the_rounds_cost():
    cap = _forge_part("### Watch the subagent cap", "### The forge's searches")
    check = _between(cap, "**Check before every round.**", "**Stop at the cap.**")
    assert "Before each candidate's round, read `data.calls_cap.left` from `brutal-scholar idea show <id> --json`" \
        in check
    assert "round 1, 2n + 2 plus one per seat that holds both attack and test" in check
    assert "(10 for the four built-in seats)" in check and "a re-check, 2k + 2 for k seats, or 3 for one seat" in check
    assert "the tournament's cost is fixed, and it runs whole" in cap
    assert "watches it, because its cost depends on how the rounds go" in cap


def test_the_forge_stops_at_the_cap_with_a_result_and_says_so():
    cap = _forge_part("### Watch the subagent cap", "### The forge's searches")
    stop = _between(cap, "**Stop at the cap.**", "**Only the retries")
    assert "If `left` is below the cost, stop forging" in stop
    assert 'Every candidate still open is "not finished: subagent cap"' in stop
    assert '"Stopped at the subagent cap (<used> of <limit>) before round <R> of <cN>"' in stop
    assert "as things stand now (Step 3)" in stop and "The stage is still done" in stop
    assert "a result, not a failure, so checkpoint it" in stop
    assert "**Only the retries of the last round can carry the run past the cap.**" in cap
    template = _forge_part("# Forge: <id>", "## Hypotheses")
    assert "Stopped at the subagent cap (<used> of <limit>) before round <R> of <cN>." in template
    candidates = _forge_part("## Candidates\n### <cN>", "## Transcript")
    assert "not finished: subagent cap, after <R> rounds" in candidates
    assert "a stop at the subagent cap are results, not failures" in _section(_skill("question-forge"), "## Step 5.")


def test_the_cap_the_skills_name_is_the_configs_and_what_idea_show_returns(cli, new_idea):
    from brutal_scholar.config import IDEA_RUN_SUBAGENT_CAP, Config
    assert Config().idea_run_subagent_cap == IDEA_RUN_SUBAGENT_CAP == 120
    for name in ("question-forge", "idea-pipeline", "idea-runner"):
        assert "`idea_run_subagent_cap`" in _skill(name) and "120 by default" in _skill(name), name
    pipeline = _between(_skill("idea-pipeline"), "### The run's subagent cap", "## Step 3.")
    assert "brutal-scholar config set idea_run_subagent_cap <number>" in pipeline
    assert "The tournament runs whole: its cost is fixed" in pipeline
    shown = cli("idea", "show", new_idea())[1]["data"]
    assert set(shown["calls_cap"]) == {"limit", "used", "left"}
    assert set(re.findall(r"`(limit|used|left)`", pipeline)) == {"limit", "used", "left"}


def test_later_rounds_re_check_with_the_open_issues_sources_and_reviewer_2():
    recheck = _forge_part("### Re-check rounds", "### The final check")
    assert "Every persona named in the `sources` (in round R-1's `panel-round1.json`) of an issue open after round " \
           "R-1's ruling, which is the check's `data.reseat`, plus `reviewer-2` always" in recheck
    assert "`forge/<cN>-r<R>/panel/recheck/<name>-open.json`" in recheck
    assert "its `severity` as the ruling left it" in recheck and "`reviewer-2` gets `[]`" in recheck
    assert "round R-1's `revision.md` and `panel-ruling.md`" in recheck
    assert "the task `ideas recheck`" in recheck and "An issue it leaves out counts as answered" in recheck
    assert "round 2 among the re-seated seats only when there are at least two of them" in recheck
    assert "2k + 2 for k seats, 3 for one seat" in recheck
    attack = _forge_part("1. **Attack.**", "2. **Testability.**")
    assert attack.startswith("1. **Attack.** Round 1: seat `reviewer-2`")
    assert "Rounds 2 to 5: the re-check takes the place of steps 1 and 2" in attack
    final = _forge_part("### The final check", "### Watch the subagent cap")
    assert "re-check seats `reviewer-2` and `historian`" in final


def test_a_round_reads_what_is_open_from_the_rulings_check():
    rule = _forge_part("3. **Rule.**", "4. **Stop or go on.**")
    assert "brutal-scholar persona check <round folder>/panel-ruling.md --task rule --pooled <round folder>/" \
           "panel-round1.json --stances <round folder>/panel-round2.json --candidate <round folder>/candidate.md " \
           "--json" in rule
    assert "An issue is **open** when the ruling leaves it at FATAL, or at MAJOR without accepting it as a stated " \
           "limitation" in rule
    for key in ("`data.open`", "`data.accepted`", "`data.reseat`"):
        assert key in rule, key
    assert "every pooled FATAL and MAJOR issue is open" in rule


def test_the_revision_may_state_a_major_issue_as_a_limitation_and_forge_md_lists_them():
    revise = _forge_part("5. **Revise.**", "6. **Search the revision.**")
    assert "A MAJOR issue may instead be answered by stating it: add a `## Limitations` section to the candidate, " \
           "or extend the one it has, one limitation per list item (`- `), each a whole statement the area chair " \
           "can quote as it stands" in revise
    assert "quoting that whole limitation exactly" in _forge_part("3. **Rule.**", "4. **Stop or go on.**")
    assert "narrows the candidate's scope and keeps its core claim" in revise
    assert "make the hypotheses claim nothing beyond it" in revise and "never a FATAL issue" in revise
    assert "Never answer an issue by hiding it" in revise
    template = _forge_part("# Forge: <id>", "## Assumptions\n- <every")
    headings = re.findall(r"(?m)^## (.+)$", template)
    assert headings.index("Minimal experiment") < headings.index("Limitations") < headings.index("Risks")
    limits = _between(template, "## Limitations", "## Risks")
    assert "accepted in round <R> (<ID>)" in limits and '"None."' in limits
    description = _skill("question-forge").split("\n---\n", 1)[0]
    assert "breadth-first" in description and "subagent cap" in description
    assert "accepted by the area chair as a stated limitation" in description
    assert "re-check" in description and "limitations" in description


def test_the_brief_says_when_the_forge_stopped_at_the_cap():
    brief, template = _brief_template()
    limits = _between(template, "## Limits of this run", "## Files")
    assert "[; the forge stopped at the subagent cap (<used> of <limit>)]" in limits
    rule = _between(brief, "**Stopped at the cap.**", "\n\n")
    assert "`forge.md`" in rule and "the calls used and the limit" in rule


def test_the_brief_shows_the_stated_limits_right_under_the_question():
    """A research question with accepted limitations is never shown without them (coordinator review, 12/13)."""
    brief, template = _brief_template()
    question = _between(template, "## Research question", "## Closest work")
    lines = [ln for ln in question.splitlines()[1:] if ln.strip()]
    assert lines[0] == "<as decided in Step 2>"
    assert lines[1] == "- Stated limitation (<ID>, round <R>): <the limitation, word for word from forge.md's Limitations>"
    rule = _between(brief, "**The stated limits come with the question.**", "\n\n")
    for said in ("`forge.md` has a `## Limitations` section", "right under the opening line",
                 "one line each with its issue ID and round", "never sees the question without its stated limits",
                 "word for word"):
        assert said in rule, said
    assert rule in _section(brief, "## Step 2.")                     # decided with the opening line
    lengths = _between(brief, "| Section | Length |", "\n\n")
    assert "then one line per stated limitation" in lengths
    forge_limits = _between(_skill("question-forge"), "## Limitations\n- <the limitation", "## Risks")
    assert "accepted in round <R> (<ID>)" in forge_limits          # where the brief takes the ID and round from
