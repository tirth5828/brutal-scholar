"""The library-mcp skill: opt-in, done by hand; the agent never edits a client's config."""
from pathlib import Path

SKILL = (Path(__file__).resolve().parents[2] / "plugins" / "brutal-scholar" / "skills" / "library-mcp"
         / "SKILL.md").read_text(encoding="utf-8")


def test_the_user_pastes_the_snippet_by_hand():
    assert "Do not open, edit or write the client's config file yourself" in SKILL
    assert "brutal-scholar mcp config --json" in SKILL and "opt-in" in SKILL


def test_the_three_tools_are_named_as_the_server_names_them():
    from brutal_scholar.mcpserver import TOOLS
    for tool in TOOLS:
        assert f"`{tool['name']}`" in SKILL
        for arg in tool["inputSchema"]["properties"]:
            assert f"`{arg}`" in SKILL, arg
