"""review assemble: the nine sections in order, ranked issues before any score, nothing invented."""
from pathlib import Path

from rvkit import draft_pdf

ISSUES = """# Issues

## Ranked issues

### I-01 FATAL: the main theorem's bound fails for k = 1
Location: p. 4, Theorem 2.

### I-02 MINOR: a typo in Table 3
Location: p. 6.

## Panel

Seven personas sat.

## Head-to-head with accepted papers

Against RoutedAttn (ICLR 2025): weaker baselines.
"""

SCORECARD = """# Scorecard

## Ranked issues

1. I-01 FATAL (p. 4)
2. I-02 MINOR (p. 6)

## Scores

Venue-calibrated 4.1/10 = 0.3 x 3 + ...

## Simulated review

Summary. Strengths. Weaknesses. Recommendation (simulation): reject.

## Confidence

Medium.
"""


def _review(paths, drafts):
    from brutal_scholar import review
    return Path(review.start(paths, draft=str(draft_pdf(drafts / "paper.pdf")), venue="iclr", year=2026,
                             track="main")["dir"])


def test_assemble_on_a_fresh_review_lists_every_stage_as_missing(paths, drafts):
    from brutal_scholar import review
    rdir = _review(paths, drafts)
    out = review.assemble(paths, rdir)
    report = (rdir / "report.md").read_text(encoding="utf-8")
    assert len(out["missing_stages"]) == 11 and all(not s["present"] for s in out["sections"])
    for n, title in enumerate(["Venue brief", "Venue-derived scoring rubric", "What this manuscript actually does",
                               "Nearest literature and novelty collisions", "Deep technical audit",
                               "Head-to-head venue benchmark", "Simulated reviewer report", "Scorecard and verdict",
                               "Salvage roadmap"], 1):
        assert f"## {n}. {title}" in report
    assert report.count("Not available") >= 9 and "/10" not in report.split("## 1.")[1]
    assert review.status(paths, rdir)["stages"][-1]["done"]          # the report stage is done


def test_assemble_puts_ranked_issues_first_and_sections_in_order(cli, paths, drafts):
    rdir = _review(paths, drafts)
    for name, text in {"integrity.md": "# Integrity\n\n## Summary\n\nNo hidden text.\n\n## Details\n\nlong\n",
                       "venue-brief.md": "# Brief\n\n## Scope\n\nICLR scope.\n",
                       "venue-check.md": "## Rules\n\nPage limit: pass.\n",
                       "rubric.md": "## Dimensions\n\nSoundness 30%.\n",
                       "claims-ledger.md": "## Claims\n\nC1 p.1\n",
                       "issues.md": ISSUES, "scorecard.md": SCORECARD,
                       "salvage.md": "## Final call\n\nRepair and submit.\n",
                       "language.md": "## Summary\n\nTwelve findings.\n"}.items():
        (rdir / name).write_text(text, encoding="utf-8")
    code, out = cli("review", "assemble", str(rdir))
    assert code == 0, out
    report = (rdir / "report.md").read_text(encoding="utf-8")
    order = [report.index(h) for h in ("## Integrity", "## Ranked issues (read these before any score)",
                                       "## 1. Venue brief", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7.",
                                       "## 8.", "## 9.")]
    assert order == sorted(order)
    assert report.index("I-01 FATAL") < report.index("4.1/10")             # issues before any score
    assert report.index("Against RoutedAttn") > report.index("## 6.")       # head-to-head in its own section
    assert report.count("Against RoutedAttn") == 1
    assert report.index("Recommendation (simulation)") > report.index("## 7.")
    sec8 = report[report.index("## 8."):report.index("## 9.")]
    assert "4.1/10" in sec8 and "I-02 MINOR (p. 6)" not in sec8 and "Recommendation" not in sec8
    assert "No hidden text." in report and "long" not in report.split("## Ranked issues")[0]
    assert "## 4. Nearest literature and novelty collisions\n\n_Not available: the `novelty` stage" in report
    assert "Twelve findings." in report and "`language.patch`" in report
    assert "data to report" in report
    missing = out["data"]["missing_stages"]
    assert missing == ["manuscript", "novelty", "language", "re-present"]   # anonymized.md and the patch are missing
    assert out["data"]["ranked_issues_from"] == "scorecard.md"


def test_without_a_scorecard_the_ranked_issues_come_from_the_audit(paths, drafts):
    from brutal_scholar import review
    rdir = _review(paths, drafts)
    (rdir / "issues.md").write_text(ISSUES, encoding="utf-8")
    out = review.assemble(paths, rdir)
    report = (rdir / "report.md").read_text(encoding="utf-8")
    assert out["ranked_issues_from"].startswith("issues.md")
    assert report.index("I-01 FATAL") < report.index("## 1. Venue brief")
    assert "## 8. Scorecard and verdict\n\n_Not available" in report
