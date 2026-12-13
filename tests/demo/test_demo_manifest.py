"""The demo's manifest and record templates, checked without installing anything."""
import json
import re
import shutil
from datetime import date

import pytest

from demokit import FIXTURES, SOURCE

ALLOWED = {"http://creativecommons.org/licenses/by/4.0/",
           "http://creativecommons.org/licenses/by-sa/4.0/",
           "http://creativecommons.org/publicdomain/zero/1.0/"}


def test_every_licence_is_one_of_the_three_allowed(manifest):
    from brutal_scholar.demo import ALLOWED_LICENCES
    assert set(ALLOWED_LICENCES) == ALLOWED == set(manifest["licences_allowed"])
    for p in manifest["papers"]:
        assert p["licence"] in ALLOWED, p["arxiv"]


def test_the_manifest_matches_what_arxiv_recorded(manifest):
    """Licences from arXiv's OAI-PMH records; versions, titles and authors from the arXiv API (fixture)."""
    record = json.loads((FIXTURES / "arxiv-records.json").read_text(encoding="utf-8"))["papers"]
    assert {p["arxiv"] for p in manifest["papers"]} == set(record)
    for p in manifest["papers"]:
        r = record[p["arxiv"]]
        assert p["licence"] == r["licence"], p["arxiv"]
        assert (p["version"], p["title"], p["authors"]) == (r["version"], r["title"], r["authors"]), p["arxiv"]
        assert p["year"] == int(r["published"][:4])
        assert "oaipmh.arxiv.org" in r["oai_request"]


def test_twenty_papers_on_two_themes_and_one_draft(manifest):
    papers = manifest["papers"]
    refs = [p for p in papers if p["role"] == "reference"]
    drafts = [p for p in papers if p["role"] == "draft"]
    assert len(refs) == 20 and len(drafts) == 1
    assert manifest["draft"] == drafts[0]["arxiv"]
    assert "posing as" in drafts[0]["note"]
    for theme in manifest["themes"]:
        assert sum(p["theme"] == theme for p in refs) >= 8
    years = [p["year"] for p in refs]
    assert min(years) <= 2022 and max(years) >= 2025          # classics and recent work
    assert len({p["arxiv"] for p in papers}) == len(papers)


def test_file_names_are_short_and_links_pin_a_version(manifest):
    files = [p["file"] for p in manifest["papers"]]
    assert len(set(f.casefold() for f in files)) == len(files)
    for p in manifest["papers"]:
        assert len(p["file"]) <= 40 and p["file"].endswith(".pdf") and ".." not in p["file"]
        assert p["pdf"] == f"https://arxiv.org/pdf/{p['arxiv']}{p['version']}"
        assert p["abs"] == f"https://arxiv.org/abs/{p['arxiv']}{p['version']}"


def test_the_fictional_researcher_wrote_none_of_the_papers(manifest):
    from brutal_scholar.config import AuthorIdentity
    from brutal_scholar.kinds import decide_kind
    from brutal_scholar.model import Author
    me = AuthorIdentity(names=[manifest["researcher"]["name"]])
    for p in manifest["papers"]:
        kind, _ = decide_kind([Author(name=n) for n in p["authors"]], has_public_record=True, identity=me)
        assert kind == "reference", p["arxiv"]


@pytest.mark.parametrize("change, problem", [
    (lambda m: m["papers"][0].update(licence="http://arxiv.org/licenses/nonexclusive-distrib/1.0/"), "licence"),
    (lambda m: m["papers"][0].update(file="../outside.pdf"), "file name"),
    (lambda m: m["papers"][0].update(pdf="https://example.org/x.pdf"), "PDF link"),
    (lambda m: m["papers"][0].update(role="draft"), "exactly one draft"),
])
def test_a_bad_manifest_is_refused(tmp_path, manifest, change, problem):
    from brutal_scholar.demo import load_manifest
    from brutal_scholar.errors import UsageError
    bad = json.loads(json.dumps(manifest))
    change(bad)
    (tmp_path / "manifest.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(UsageError) as caught:
        load_manifest(tmp_path)
    assert problem in caught.value.message and caught.value.code == "DEMO_MANIFEST_BAD"


def test_the_templates_render_every_token(tmp_path):
    from brutal_scholar.demo import render
    day = date(2026, 12, 13)
    for template in sorted((SOURCE / "records").rglob("*")) + sorted((SOURCE / "seeds").glob("*.md")):
        if template.is_file():
            text = render(template.read_text(encoding="utf-8"), tmp_path, day)
            assert "{{" not in text and "}}" not in text, template.name


def test_dates_follow_the_install_day(tmp_path):
    from brutal_scholar.demo import render, venue_year
    assert render("'{{date:+21}}' {{year:+21}}", tmp_path, date(2026, 12, 13)) == "'2027-01-03' 2027"
    assert render("{{time:-1T07:42:31}}", tmp_path, date(2026, 12, 13)) == "2026-12-12T07:42:31+00:00"
    assert venue_year(date(2027, 9, 30)) == 2028 and venue_year(date(2027, 5, 1)) == 2027


def test_the_seed_file_name_follows_the_inbox_format():
    from brutal_scholar.demo import seed_file_name
    name = seed_file_name("2026-12-12T07:42:31+00:00", "vague")
    assert re.fullmatch(r"20261212-074231-[0-9a-f]{4}\.md", name)
    assert name == seed_file_name("2026-12-12T07:42:31+00:00", "vague")


def test_the_source_is_found_from_the_checkout_or_named(tmp_path, monkeypatch):
    from brutal_scholar.demo import find_source
    from brutal_scholar.errors import UsageError
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    assert find_source(None).resolve() == SOURCE.resolve()
    copy = tmp_path / "plugin" / "demo"
    shutil.copytree(SOURCE, copy)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(tmp_path / "plugin"))
    assert find_source(None) == copy
    with pytest.raises(UsageError) as caught:
        find_source(str(tmp_path / "nowhere"))
    assert caught.value.code == "DEMO_SOURCE_MISSING" and "--source" in caught.value.fix
