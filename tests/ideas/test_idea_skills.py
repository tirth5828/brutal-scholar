"""What the idea skills promise, pinned against what the command does (fixes from the 12/13 dry run)."""
import re
from pathlib import Path

from brutal_scholar import ideas
from brutal_scholar.cli import build_parser
from brutal_scholar.records import read_record

SKILLS = Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills"


def _skill(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def _section(text, heading):
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:end if end > 0 else len(text)]


def test_the_front_matter_goes_into_idea_md_and_only_the_text_into_seed_md(cli, paths):
    text = "Seed with a --- line\n---\nand a second part\n"
    out = cli("idea", "capture", text, "--via", "remote")[1]["data"]
    inbox_meta, _ = read_record(paths.inbox / out["file"])
    raw = (paths.inbox / out["file"]).read_bytes()
    taken = cli("idea", "intake", out["file"])[1]["data"]
    folder = paths.ideas / taken["id"]
    assert (folder / "seed.md").read_bytes() == text.encode("utf-8")
    meta, _ = read_record(folder / "idea.md")
    assert ideas.parse_time(meta["captured"]) == ideas.parse_time(inbox_meta["captured"])
    assert meta["captured_via"] == "remote" == inbox_meta["via"]
    assert (paths.inbox_done / out["file"]).read_bytes() == raw          # the inbox file is kept as it was


def test_no_skill_or_help_says_the_whole_inbox_file_is_copied():
    pipeline = _skill("idea-pipeline")
    assert "copies the seed byte for byte" not in pipeline
    said = pipeline[pipeline.index("What intake does with the inbox file"):]
    assert "front matter" in said and "`idea.md`" in said and "`captured_via`" in said
    parser = build_parser()
    help_text = parser._subparsers._group_actions[0].choices["idea"].format_help()
    assert "verbatim" not in help_text
    from brutal_scholar.cli import idea as idea_cli
    assert "front matter" in idea_cli.__doc__ and "verbatim" not in idea_cli.__doc__


def test_the_pipeline_takes_in_a_seed_the_user_names():
    step1 = _section(_skill("idea-pipeline"), "## Step 1.")
    named = step1[step1.index("**The user named an inbox seed**"):step1.index("**No idea named:**")]
    assert "brutal-scholar idea intake <file> --mode <mode> --json" in named
    assert "inbox/<file>" in named and "`brutal-scholar idea inbox`" in named


def test_the_pipeline_budgets_source_searches_before_prior_work():
    pipeline = _skill("idea-pipeline")
    budget = pipeline[pipeline.index("### Budget the source searches"):pipeline.index("### Pause rather")]
    assert "brutal-scholar sources budget --json" in budget and "Before the prior-work" in budget
    assert re.search(r"\| quick \| at most 6 \|", budget) and re.search(r"\| full \| at most 20 \|", budget)
    assert "scale the allowance down" in budget and "Limits of this search" in budget
    assert "data.openalex.searches_left" in budget


def test_the_budget_field_the_pipeline_names_is_what_the_command_returns(cli):
    code, out = cli("sources", "budget")                  # sends nothing
    assert code == 0, out
    assert isinstance(out["data"]["openalex"]["searches_left"], int)


def test_intake_has_one_rule_for_listing_and_linking_projects():
    step7 = _section(_skill("idea-intake"), "## Step 7.")
    assert "**List**" in step7 and "**Link**" in step7
    link = step7[step7.index("**Link**"):]
    assert "names the project itself" in link and "researcher says so" in link
    assert "never link" in link
    assert "brutal-scholar project link <slug> --entry <entry id>" in step7      # the hits path needs this
    assert "when the evidence is strong" not in step7 and "at least three of the top five" in step7


def test_intake_says_waiting_seeds_are_compared():
    step6 = _section(_skill("idea-intake"), "## Step 6.")
    assert 'kind: "inbox"' in step6 and "compared_inbox" in step6
    assert "Never take it in, move it or edit it" in step6


def test_the_brief_template_has_likely_projects():
    brief = _skill("idea-brief")
    template = brief[brief.index("# Brief: <id>"):brief.index("The brief is read in one sitting")]
    headings = re.findall(r"(?m)^## (.+)$", template)
    assert "Likely projects" in headings
    assert headings.index("Old ideas this touches") < headings.index("Likely projects") < headings.index("Files")
