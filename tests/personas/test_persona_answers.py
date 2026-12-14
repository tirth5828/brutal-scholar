"""A seat's answer is a file the caller names, checked by `persona check` (dry run 2026-12-13).

In that run the mathematician's round-1 answer lacked `severity` in 7 of 15 forge rounds, one
seat's hand-back was cut off before its JSON, and one hand-back differed from the transcript.
The caller now reads the file, never the message; the check names every problem, gives the exact
text for the one retry, keeps what fits and lists what it rejects. Recusal is recorded apart from
a skip, and the chair is never recused.
"""
import json

import pytest

from brutal_scholar import personas as P
from brutal_scholar.errors import UsageError

ITEM = {"location": "Method, step 2", "claim": "The swap isolates the scorer.", "finding": "It also moves the passages.",
        "severity": "MAJOR", "evidence": "candidate.md, Method: 'both retrievers return different sets'.",
        "fix": "Fix the passages and swap only the scores."}


def write(tmp_path, data, name="answer.json"):
    p = tmp_path / name
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def test_a_good_round_1_answer_is_kept_whole(tmp_path):
    out = P.check_answer("review round 1", [ITEM, {**ITEM, "severity": "UNCERTAIN"}])
    assert out["ok"] and out["retry"] is None and len(out["kept"]) == 2
    assert out["counts"] == {"FATAL": 0, "MAJOR": 1, "MINOR": 0, "UNCERTAIN": 1}


def test_an_empty_list_is_a_valid_answer():
    assert P.check_answer("ideas attack", [])["ok"]


def test_the_dry_runs_missing_severity_is_rejected_with_the_exact_reason():
    no_severity = {k: v for k, v in ITEM.items() if k != "severity"}
    out = P.check_answer("ideas test", [ITEM, no_severity, {**ITEM, "severity": "major"}, {**ITEM, "evidence": " "},
                                        {**ITEM, "severity": " MAJOR"}])
    assert not out["ok"] and len(out["kept"]) == 1
    assert out["rejected"] == [
        {"index": 1, "reasons": ["`severity` is missing"]},
        {"index": 2, "reasons": ["`severity` is 'major', not one of FATAL, MAJOR, MINOR, UNCERTAIN"]},
        {"index": 3, "reasons": ["`evidence` is empty"]},
        {"index": 4, "reasons": ["`severity` is ' MAJOR', not one of FATAL, MAJOR, MINOR, UNCERTAIN"]},
    ]
    assert "element 1: `severity` is missing" in out["retry"] and "same file" in out["retry"]


@pytest.mark.parametrize("key", P.ITEM_KEYS)
def test_each_of_the_six_keys_is_required(key):
    out = P.check_answer("review round 1", [{k: v for k, v in ITEM.items() if k != key}])
    assert out["rejected"][0]["reasons"][0] == f"`{key}` is missing"


@pytest.mark.parametrize("text, problem", [
    (None, "there is no answer file"),
    ("", "is empty"),
    ("Here are my items: [", "not valid JSON"),
    (json.dumps({"items": [ITEM]}), "not a JSON list"),
])
def test_a_whole_answer_problem_rejects_everything_and_asks_for_a_retry(tmp_path, text, problem):
    path = tmp_path / "missing.json" if text is None else write(tmp_path, text)
    data, why = P.load_answer(path)
    out = P.check_answer("review round 1", data, problem=why)
    assert not out["ok"] and out["kept"] == [] and problem in out["problems"][0] and problem in out["retry"]


def test_a_file_wrapped_in_one_json_fence_is_read(tmp_path):
    data, why = P.load_answer(write(tmp_path, "```json\n" + json.dumps([ITEM]) + "\n```\n"))
    assert why is None and data == [ITEM]


def test_round_2_stances_are_checked_against_the_pooled_ids_and_marked_own():
    pooled = [{"id": "P01", "sources": [{"persona": "historian", "index": 0}]},
              {"id": "P02", "sources": [{"persona": "empiricist", "index": 2}]}]
    stances = [{"item": "P01", "stance": "support", "evidence": "row 3"},
               {"item": "P02", "stance": "challenge", "evidence": "Table 2"},
               {"item": "P09", "stance": "support", "evidence": "x"},
               {"item": "P02", "stance": "agree", "evidence": ""},
               {"item": "P01", "stance": "support", "evidence": "again"}]
    out = P.check_answer("review round 2", stances, ids=["P01", "P02"], pooled=pooled, seat="historian")
    assert [(s["item"], s["own"]) for s in out["kept"]] == [("P01", True), ("P02", False)]
    reasons = {r["index"]: r["reasons"] for r in out["rejected"]}
    assert reasons[2] == ["`item` 'P09' is not a pooled ID"]
    assert "`stance` is 'agree', not support or challenge" in reasons[3] and "`evidence` is empty" in reasons[3]
    assert reasons[4] == ["a second stance on P01"]


def test_a_proposal_needs_its_five_fields_and_a_short_title():
    good = {"title": "Swap only the scorer", "question": "q", "change": "c", "first_test": "t", "evidence": "row 2"}
    long = {**good, "title": " ".join(["word"] * 13)}
    out = P.check_answer("ideas propose", [good, long, {**good, "first_test": ""}])
    assert len(out["kept"]) == 1
    assert out["rejected"][0]["reasons"] == ["`title` has more than 12 words"]
    assert out["rejected"][1]["reasons"] == ["`first_test` is empty"]


def test_a_judges_answer_covers_its_pairs_with_all_five_criteria():
    crit = {"distance": "a", "feasibility": "a", "impact": "b", "fun": "tie", "defensibility": "a"}
    answer = [{"a": "c1", "b": "c2", "criteria": crit, "why": "c1 names its closest work."},
              {"a": "c4", "b": "c3", "winner": "b", "criteria": crit, "why": "x"},     # given flipped
              {"a": "c5", "b": "c6", "criteria": crit, "why": "x"}]
    out = P.check_answer("ideas judge", answer, pairs=[("c1", "c2"), ("c3", "c4"), ("c7", "c8")])
    assert [j["a"] for j in out["kept"]] == ["c1"]
    reasons = {r["index"]: r["reasons"] for r in out["rejected"]}
    assert reasons[1] == ["`winner` is 'b' but your criteria give 'a'; leave `winner` out (the command computes it)"]
    assert reasons[2] == ["'c5' against 'c6' is not one of your pairs"]
    assert out["missing_pairs"] == [{"a": "c7", "b": "c8"}]
    assert "no judgment on c7 against c8" in out["retry"]
    partial = P.check_answer("ideas judge", [{"a": "c1", "b": "c2", "criteria": {"fun": "a", "impact": "maybe"},
                                              "why": "x"}], pairs=[("c1", "c2")])
    assert partial["rejected"][0]["reasons"] == ["no verdict on distance, feasibility, defensibility",
                                                 "verdicts must be a, b or tie: impact is 'maybe'"]


def test_the_chairs_pool_covers_round_1_once_in_the_fixed_order():
    items = {"historian": [ITEM, ITEM], "empiricist": [ITEM]}
    pooled = [{**ITEM, "id": "P01", "sources": [{"persona": "historian", "index": 0, "severity": "MAJOR"},
                                                {"persona": "empiricist", "index": 0, "severity": "MAJOR"}]},
              {**ITEM, "id": "P02", "severity": "MINOR", "sources": [{"persona": "historian", "index": 1}]}]
    assert P.check_answer("pool", pooled, items=items)["ok"]
    bad = [{**pooled[1], "id": "P01"}, {**pooled[0], "id": "P03", "sources": pooled[0]["sources"] +
                                        [{"persona": "historian", "index": 1}, {"persona": "reviewer-2", "index": 0}]}]
    out = P.check_answer("pool", bad, items=items)
    text = " | ".join(out["problems"])
    assert not out["ok"] and out["kept"] == []
    assert "element 1 has the id 'P03', not P02" in text
    assert "not in the fixed order: FATAL, then MAJOR, MINOR and UNCERTAIN" in text
    assert "historian item 1 sits in 2 pooled items' sources, not one" in text
    assert "reviewer-2 item 0, which round 1 does not have" in text


def test_the_chairs_ruling_on_split_pairs():
    out = P.check_answer("split", [{"a": "c1", "b": "c2", "winner": "tie", "why": "Neither separates."},
                                   {"a": "c3", "b": "c4", "winner": "c3", "why": "x"}],
                         pairs=[("c1", "c2"), ("c3", "c4")])
    assert len(out["kept"]) == 1 and out["rejected"][0]["reasons"] == ["`winner` is 'c3', not a, b or tie"]


@pytest.mark.parametrize("raw", ["review-round-1", "Review round 1", "review_round_1"])
def test_task_names_are_forgiving_but_unknown_ones_are_refused(raw):
    assert P.task_name(raw) == "review round 1"
    with pytest.raises(UsageError):
        P.task_name("review round 3")


# -- through the command ----------------------------------------------------------------------------

def test_check_through_the_command_needs_no_data_folder(cli, tmp_path):
    path = write(tmp_path, [ITEM, {k: v for k, v in ITEM.items() if k != "severity"}])
    code, out = cli("persona", "check", path, "--task", "review-round-1", data=False)
    assert code == 0 and out["data"]["ok"] is False and len(out["data"]["kept"]) == 1
    assert out["data"]["task"] == "review round 1" and out["data"]["retry"].startswith("Your answer file failed")


def test_check_reads_the_pooled_ids_and_round_1_from_the_panel_file(cli, tmp_path):
    r1 = {"items": {"historian": [ITEM]},
          "pooled": [{**ITEM, "id": "P01", "sources": [{"persona": "historian", "index": 0}]}]}
    panel = write(tmp_path, r1, "panel-round1.json")
    stances = write(tmp_path, [{"item": "P01", "stance": "support", "evidence": "row 1"}], "historian.json")
    code, out = cli("persona", "check", stances, "--task", "review round 2", "--pooled", panel,
                    "--seat", "historian")
    assert code == 0 and out["data"]["ok"] and out["data"]["kept"][0]["own"] is True
    pool = write(tmp_path, r1["pooled"], "pool.json")
    code, out = cli("persona", "check", pool, "--task", "pool", "--items", panel)
    assert code == 0 and out["data"]["ok"]
    code, out = cli("persona", "check", stances, "--task", "review round 2")
    assert code == 2 and "--pooled" in out["error"]["fix"]
    code, out = cli("persona", "check", stances, "--task", "ideas-judge", "--pairs", "c1-c2")
    assert code == 2 and "c1:c2" in out["error"]["fix"]


def test_a_recused_seat_is_recorded_apart_and_the_chair_is_never_recused(cli):
    code, out = cli("persona", "panel", "--panel", "ideas", "--recuse", "empiricist=wrote revision 2",
                    "--skip", "mad-scientist=critique seats attack and test only")
    assert code == 0
    names = [s["name"] for s in out["data"]["seats"]]
    assert "empiricist" not in names and "mad-scientist" not in names
    assert out["data"]["recused"] == [{"name": "empiricist", "reason": "wrote revision 2"}]
    assert out["data"]["skipped"] == [{"name": "mad-scientist", "reason": "critique seats attack and test only"}]
    code, out = cli("persona", "panel", "--panel", "review", "--recuse", "area-chair")
    assert code == 2 and "never writes or revises" in out["error"]["fix"]
    code, out = cli("persona", "panel", "--panel", "review", "--recuse", "historian")
    assert out["data"]["recused"] == [{"name": "historian", "reason": "the persona wrote the revision under review"}]


def test_seats_get_read_grep_glob_and_write_only():
    assert P.TOOLS == "Read, Grep, Glob, Write"


# -- the chair's ruling: one row per pooled item, the fixed vocabulary, the round-2 counts --------------

def _panel(tmp_path):
    r1 = {"seats": [{"name": n, "model": "sonnet"} for n in ("historian", "empiricist", "reviewer-2")],
          "pooled": [{**ITEM, "id": "P01", "sources": [{"persona": "historian", "index": 0},
                                                       {"persona": "empiricist", "index": 0}]},
                     {**ITEM, "id": "P02", "severity": "MINOR", "sources": [{"persona": "reviewer-2", "index": 0}]}]}
    r2 = {"stances": {"historian": [{"item": "P01", "stance": "support", "evidence": "x", "own": True}],
                      "reviewer-2": [{"item": "P01", "stance": "support", "evidence": "y", "own": False},
                                     {"item": "P02", "stance": "support", "evidence": "z", "own": True}],
                      "empiricist": [{"item": "P02", "stance": "challenge", "evidence": "Table 2", "own": False}]}}
    return write(tmp_path, r1, "panel-round1.json"), write(tmp_path, r2, "panel-round2.json")


RULING = """# Panel ruling

## Items

| ID | Location | Finding | Severity | Raised by | Round 2 | Ruling |
|---|---|---|---|---|---|---|
| P01 | Method, step 2 | Moves the passages | MAJOR | 2 of 3 | 1 independent support, 1 own support, 0 challenge | stands |
| P02 | Method, step 2 | Moves the passages | UNCERTAIN (from MINOR) | 1 of 3 | 0 independent support, 1 own support, 1 challenge | downgraded (narrowed) |
"""


def test_a_ruling_in_the_fixed_form_passes(tmp_path):
    r1, r2 = _panel(tmp_path)
    out = P.check_ruling(RULING, P.load_json(r1), P.load_json(r2))
    assert out["ok"] and out["problems"] == [] and out["rows"] == 2


@pytest.mark.parametrize("change, problem", [
    (("| stands |", "| stands (one sub-claim struck, see Disputes) |"),
     "P01: the ruling 'stands (one sub-claim struck, see Disputes)' is not one of stands, upheld, downgraded"),
    (("1 independent support, 1 own support, 0 challenge", "2 support, 0 challenge"),
     "P01: Round 2 reads '2 support, 0 challenge', not '1 independent support, 1 own support, 0 challenge'"),
    (("| 2 of 3 |", "| 3 of 3 |"), "P01: Raised by reads '3 of 3', not '2 of 3'"),
    (("| UNCERTAIN (from MINOR) |", "| UNCERTAIN |"), "P02: downgraded, so Severity reads '<new> (from MINOR)'"),
    (("| downgraded (narrowed) |", "| upgraded |"), "P02: upgraded, but UNCERTAIN is not above MINOR"),
    (("| P02 |", "| P03 |"), "P03 is not a pooled ID"),
])
def test_a_ruling_off_the_fixed_form_is_named(tmp_path, change, problem):
    r1, r2 = _panel(tmp_path)
    out = P.check_ruling(RULING.replace(*change), P.load_json(r1), P.load_json(r2))
    assert not out["ok"]
    assert any(p.startswith(problem) for p in out["problems"]), out["problems"]


def test_a_dismissed_item_reads_none_and_takes_no_note(tmp_path):
    r1, r2 = _panel(tmp_path)
    text = RULING.replace("| UNCERTAIN (from MINOR) |", "| none |").replace("downgraded (narrowed)", "dismissed")
    assert P.check_ruling(text, P.load_json(r1), P.load_json(r2))["ok"]
    bad = text.replace("| dismissed |", "| dismissed (narrowed) |")
    assert not P.check_ruling(bad, P.load_json(r1), P.load_json(r2))["ok"]


def test_the_ruling_check_through_the_command(cli, tmp_path):
    r1, r2 = _panel(tmp_path)
    md = write(tmp_path, "```markdown\n" + RULING.replace("| P02 |", "| P09 |") + "```", "ruling.md")
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, "--stances", r2, data=False)
    assert code == 0 and not out["data"]["ok"]
    assert "P02 has no row in the Items table" in out["data"]["retry"]
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, data=False)
    assert code == 2 and "--stances" in out["error"]["fix"]


def test_the_review_rulings_check_also_says_what_is_open_and_whom_a_re_check_seats(tmp_path):
    r1, r2 = _panel(tmp_path)
    out = P.check_ruling(RULING, P.load_json(r1), P.load_json(r2))
    assert out["open"] == ["P01"] and out["accepted"] == []          # P02 went down to UNCERTAIN
    assert out["reseat"] == ["empiricist", "historian"]


# -- the forge's re-check rounds (2026-12-13): a re-check task, and round 2 skipped for one seat -----------

def test_the_re_check_is_a_task_checked_like_an_attack():
    assert P.task_name("ideas-recheck") == "ideas recheck" and P.TASKS["ideas recheck"] == "item"
    no_severity = {k: v for k, v in ITEM.items() if k != "severity"}
    out = P.check_answer("ideas recheck", [ITEM, no_severity])
    assert not out["ok"] and len(out["kept"]) == 1
    assert out["rejected"] == [{"index": 1, "reasons": ["`severity` is missing"]}]
    assert P.check_answer("ideas recheck", [])["ok"]                 # every open item answered


def test_a_re_check_answer_through_the_command_needs_nothing_more(cli, tmp_path):
    path = write(tmp_path, [ITEM])
    code, out = cli("persona", "check", path, "--task", "ideas-recheck", data=False)
    assert code == 0 and out["data"]["ok"] and out["data"]["task"] == "ideas recheck"
    assert out["data"]["counts"]["MAJOR"] == 1


def _one_seat(tmp_path):
    """A re-check with one seat: round 2 skipped, its file with empty stances."""
    pooled = [{**ITEM, "id": "P01", "sources": [{"persona": "reviewer-2", "index": 0, "severity": "MAJOR"}]}]
    r1 = {"seats": [{"name": "reviewer-2", "model": "sonnet"}], "pooled": pooled}
    r2 = {"pooled": [{k: v for k, v in pooled[0].items() if k != "sources"}], "stances": {},
          "skipped": "round 2 needs two seats", "absent": [], "retries": [], "rejected": [],
          "calls": {"seats": 0, "chair": 0, "retries": 0}}
    return write(tmp_path, r1, "panel-round1.json"), write(tmp_path, r2, "panel-round2.json")


ONE_SEAT_RULING = """# Panel ruling

## Items

| ID | Location | Finding | Severity | Raised by | Round 2 | Ruling |
|---|---|---|---|---|---|---|
| P01 | Method, step 2 | Moves the passages | MAJOR | 1 of 1 | 0 independent support, 0 own support, 0 challenge | stands |
"""


def test_a_ruling_with_round_2_skipped_reads_no_stances(tmp_path, cli):
    r1, r2 = _one_seat(tmp_path)
    assert P.round2_cell("P01", P.load_json(r2)["stances"]) == "0 independent support, 0 own support, 0 challenge"
    out = P.check_ruling(ONE_SEAT_RULING, P.load_json(r1), P.load_json(r2))
    assert out["ok"], out["problems"]
    assert out["open"] == ["P01"] and out["reseat"] == ["reviewer-2"]
    bad = ONE_SEAT_RULING.replace("0 independent support, 0 own support", "1 independent support, 0 own support")
    assert not P.check_ruling(bad, P.load_json(r1), P.load_json(r2))["ok"]
    md = write(tmp_path, ONE_SEAT_RULING, "ruling.md")
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, "--stances", r2, data=False)
    assert code == 0 and out["data"]["ok"] and out["data"]["open"] == ["P01"]


# -- accepted limitations: a forge ruling may accept a MAJOR item the candidate states ----------------------

CANDIDATE = """Answers the ruling of round 1.

### c5
Swap only the scorer

## Hypotheses
- H1: on English queries, swapping the scorer alone moves nDCG@10 by at least 2 points.

## Limitations
- The study covers English-language queries only.
- Retrieval depth is fixed at k = 10,
  as in the baseline.

### Minimal experiment
Run on MS MARCO dev with the depth the baseline uses.
"""


def _forge_panel(tmp_path):
    def item(pid, sev, *names):
        return {**ITEM, "id": pid, "severity": sev,
                "sources": [{"persona": n, "index": i, "severity": sev} for i, n in enumerate(names)]}
    r1 = {"seats": [{"name": n, "model": "sonnet"} for n in ("reviewer-2", "historian", "mathematician", "empiricist")],
          "pooled": [item("P01", "FATAL", "historian"), item("P02", "FATAL", "reviewer-2"),
                     item("P03", "MAJOR", "reviewer-2", "empiricist"), item("P04", "MAJOR", "mathematician"),
                     item("P05", "MAJOR", "historian"), item("P06", "MINOR", "empiricist")]}
    r2 = {"stances": {}}
    return P.load_json(write(tmp_path, r1, "panel-round1.json")), P.load_json(write(tmp_path, r2, "panel-round2.json"))


def _row(pid, sev, raised, ruling):
    return f"| {pid} | Method | One line | {sev} | {raised} of 4 | 0 independent support, 0 own support, 0 challenge " \
           f"| {ruling} |"


FORGE_RULING = "\n".join([
    "# Panel ruling", "", "## Items", "",
    "| ID | Location | Finding | Severity | Raised by | Round 2 | Ruling |", "|---|---|---|---|---|---|---|",
    _row("P01", "FATAL", 1, "stands"), _row("P02", "MAJOR (from FATAL)", 1, "downgraded"),
    _row("P03", "MAJOR", 2, "upheld"), _row("P04", "MAJOR", 1, "stands (narrowed)"),
    _row("P05", "none", 1, "dismissed"), _row("P06", "MINOR", 1, "stands"),
    "", "## Disputes", "", "None.", "",
    "## Accepted limitations", "", "{accepted}", "",
    "## Dismissed", "", "- P05: the overlap is with a version of the work itself.", ""])

ENGLISH = '- P03: "The study covers English-language queries only." - it narrows the setting; H1 claims English only.'
DEPTH = '- P02: "Retrieval depth is fixed at k = 10, as in the baseline." - a fixed depth narrows what is compared.'


def test_a_forge_ruling_may_accept_a_major_item_the_candidate_states(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    out = P.check_ruling(FORGE_RULING.format(accepted=ENGLISH), r1, r2, CANDIDATE)
    assert out["ok"], out["problems"]
    assert out["accepted"] == ["P03"]
    assert out["open"] == ["P01", "P02", "P04"]                    # FATAL, MAJOR (from FATAL), MAJOR not accepted
    assert out["reseat"] == ["historian", "mathematician", "reviewer-2"]


def test_an_item_downgraded_to_major_may_be_accepted_and_a_quote_may_span_a_wrapped_line(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    out = P.check_ruling(FORGE_RULING.format(accepted=ENGLISH + "\n" + DEPTH), r1, r2, CANDIDATE)
    assert out["ok"], out["problems"]
    assert out["accepted"] == ["P03", "P02"] and out["open"] == ["P01", "P04"]
    assert out["reseat"] == ["historian", "mathematician"]


def test_an_item_upgraded_to_major_may_be_accepted(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    text = FORGE_RULING.replace(_row("P06", "MINOR", 1, "stands"), _row("P06", "MAJOR (from MINOR)", 1, "upgraded"))
    out = P.check_ruling(text.format(accepted=ENGLISH.replace("P03", "P06")), r1, r2, CANDIDATE)
    assert out["ok"], out["problems"]
    assert out["accepted"] == ["P06"]
    assert "P06" not in out["open"] and "P03" in out["open"]


@pytest.mark.parametrize("accepted", ["None.", ""])
def test_a_ruling_that_accepts_nothing_passes_with_or_without_the_candidate(tmp_path, accepted):
    r1, r2 = _forge_panel(tmp_path)
    text = FORGE_RULING.format(accepted=accepted)
    for candidate in (None, CANDIDATE):
        out = P.check_ruling(text, r1, r2, candidate)
        assert out["ok"], out["problems"]
        assert out["accepted"] == [] and out["open"] == ["P01", "P02", "P03", "P04"]
    no_section = text[:text.index("## Accepted limitations")] + text[text.index("## Dismissed"):]
    assert P.check_ruling(no_section, r1, r2)["ok"]


@pytest.mark.parametrize("line, problem", [
    (ENGLISH.replace("P03", "P01"), "accepted limitation P01: P01 is ruled FATAL, and a FATAL item is never accepted"),
    (ENGLISH.replace("P03", "P05"), "accepted limitation P05: P05 is dismissed, so there is nothing to accept"),
    (ENGLISH.replace("P03", "P06"), "accepted limitation P06: P06 is ruled MINOR: only an item ruled MAJOR"),
    (ENGLISH.replace("P03", "P09"), "accepted limitation P09: P09 is not a pooled ID"),
    (ENGLISH + "\n" + ENGLISH, "accepted limitation P03 is listed twice"),
    (ENGLISH.replace("English-language queries only", "every language"),
     "accepted limitation P03: the quote is not one of the limitations in the candidate's ## Limitations section"),
    ('- P03: "English-language" - one word of it.',
     "accepted limitation P03: the quote is only part of a limitation: quote the whole limitation"),
    ('- P03: "The study covers English-language queries" - most of it.',
     "accepted limitation P03: the quote is only part of a limitation: quote the whole limitation"),
    ('- P03: "Retrieval depth is fixed at k = 10," - the first line of a wrapped item.',
     "accepted limitation P03: the quote is only part of a limitation"),
    ('- P03: "The study covers English-language queries only. Retrieval depth is fixed at k = 10, as in the '
     'baseline." - two limitations in one.',
     "accepted limitation P03: the quote is not one of the limitations"),
    ('- P03: "Run on MS MARCO dev with the depth the baseline uses." - it narrows the data.',
     "accepted limitation P03: the quote is in the candidate but outside its ## Limitations section"),
    ('- P03: "Swap only the scorer" - the title says so.',
     "accepted limitation P03: the quote is in the candidate but outside its ## Limitations section"),
    ("- P03 English only, a narrower setting", "Accepted limitations: '- P03 English only, a narrower setting' is not "
                                              "a line of the form - P03: \""),
])
def test_an_accepted_limitation_that_breaks_a_condition_is_named(tmp_path, line, problem):
    r1, r2 = _forge_panel(tmp_path)
    out = P.check_ruling(FORGE_RULING.format(accepted=line), r1, r2, CANDIDATE)
    assert not out["ok"]
    assert any(p.startswith(problem) for p in out["problems"]), out["problems"]
    assert problem.split(":")[0] in out["retry"] and "panel-ruling.md" in out["retry"]
    if "twice" not in problem:                                       # an acceptance that fails closes nothing
        assert "P03" in out["open"] or "P03" not in line
    else:                                                            # the first of the two lines still stands
        assert out["accepted"] == ["P03"]


def test_only_a_forge_ruling_may_accept_a_limitation(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    out = P.check_ruling(FORGE_RULING.format(accepted=ENGLISH), r1, r2)
    assert not out["ok"] and out["accepted"] == [] and "P03" in out["open"]
    assert out["problems"] == ["the Accepted limitations section lists P03, but only a forge ruling may accept "
                               "limitations: pass --candidate"]


def test_a_candidate_with_no_limitations_section_has_nothing_to_accept(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    bare = CANDIDATE[:CANDIDATE.index("## Limitations")] + CANDIDATE[CANDIDATE.index("### Minimal"):]
    out = P.check_ruling(FORGE_RULING.format(accepted=ENGLISH), r1, r2, bare)
    assert out["problems"] == ["accepted limitation P03: the candidate has no ## Limitations section"]


def test_the_forge_ruling_check_through_the_command(cli, tmp_path):
    pooled, _ = _forge_panel(tmp_path)
    r1 = write(tmp_path, pooled, "r1.json")
    r2 = write(tmp_path, {"stances": {}}, "r2.json")
    cand = write(tmp_path, CANDIDATE, "candidate.md")
    md = write(tmp_path, FORGE_RULING.format(accepted=ENGLISH), "ruling.md")
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, "--stances", r2, "--candidate", cand,
                    data=False)
    assert code == 0 and out["data"]["ok"], out
    assert out["data"]["accepted"] == ["P03"] and out["data"]["open"] == ["P01", "P02", "P04"]
    assert out["data"]["reseat"] == ["historian", "mathematician", "reviewer-2"]
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, "--stances", r2, data=False)
    assert code == 0 and not out["data"]["ok"] and "pass --candidate" in out["data"]["retry"]
    code, out = cli("persona", "check", md, "--task", "rule", "--pooled", r1, "--stances", r2,
                    "--candidate", tmp_path / "nowhere.md", data=False)
    assert code == 2 and "candidate.md" in out["error"]["fix"]
    code, out = cli("persona", "check", md, "--task", "ideas-recheck", "--candidate", cand, data=False)
    assert code == 2 and "--task rule" in out["error"]["fix"]


def test_the_quote_is_one_whole_limitation_a_trailing_period_aside(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    no_period = ENGLISH.replace("queries only.", "queries only")
    out = P.check_ruling(FORGE_RULING.format(accepted=no_period), r1, r2, CANDIDATE)
    assert out["ok"], out["problems"]
    added = CANDIDATE.replace("as in the baseline.", "as in the baseline")      # the item without its period
    assert P.check_ruling(FORGE_RULING.format(accepted=DEPTH), r1, r2, added)["ok"]


def test_limitations_may_be_numbered_or_starred_and_wrap_over_lines(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    numbered = CANDIDATE.replace("- The study covers", "1. The study covers").replace("- Retrieval depth", "* Retrieval depth")
    out = P.check_ruling(FORGE_RULING.format(accepted=ENGLISH + "\n" + DEPTH), r1, r2, numbered)
    assert out["ok"], out["problems"]
    assert P.limitation_items("\n- One,\n  wrapped.\n\nProse after a blank line.\n2) Two\n") == \
        ["One, wrapped.", "Two"]


def test_a_limitations_section_with_no_list_items_has_nothing_to_accept(tmp_path):
    r1, r2 = _forge_panel(tmp_path)
    prose = CANDIDATE.replace("- The study covers", "The study covers").replace("- Retrieval depth", "Retrieval depth")
    out = P.check_ruling(FORGE_RULING.format(accepted=ENGLISH), r1, r2, prose)
    assert out["problems"] == ["accepted limitation P03: the candidate's ## Limitations section lists no limitation "
                               "(one per list item)"]
