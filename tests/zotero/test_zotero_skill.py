"""The library-zotero skill: read-only, the exact setting to tick, a preview before the import."""
from pathlib import Path

SKILL = (Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "library-zotero"
         / "SKILL.md").read_text(encoding="utf-8")


def test_it_names_the_setting_the_command_names():
    from brutal_scholar.zotero import SETTING
    assert SETTING in SKILL


def test_read_only_and_a_preview_first():
    assert "never writes to Zotero" in SKILL and "read-only" in SKILL
    assert SKILL.index("--dry-run") < SKILL.index("## Import")
    for code in ("ZOTERO_NOT_RUNNING", "ZOTERO_API_OFF", "ZOTERO_NO_LOCAL_API"):
        assert code in SKILL
