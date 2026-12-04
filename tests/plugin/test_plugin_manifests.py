"""The plugin's manifests and its one version number."""
import json
import tomllib
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]
PLUGIN = CODE / "plugins" / "brutal-scholar"


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_plugin_manifest_is_valid_json_with_the_fixed_name():
    manifest = _json(PLUGIN / ".claude-plugin" / "plugin.json")
    assert manifest["name"] == "brutal-scholar"
    assert manifest["description"]


def test_marketplace_lists_the_plugin_at_a_path_that_exists():
    market = _json(CODE / ".claude-plugin" / "marketplace.json")
    plugin = _json(PLUGIN / ".claude-plugin" / "plugin.json")
    assert market["name"] == "brutal-scholar-marketplace"
    entries = [e for e in market["plugins"] if e["name"] == plugin["name"]]
    assert len(entries) == 1
    source = (CODE / entries[0]["source"]).resolve()
    assert source == PLUGIN.resolve()
    assert (source / ".claude-plugin" / "plugin.json").is_file()
    # The version lives in plugin.json only: set in both places, the two can drift.
    assert "version" not in entries[0]


def test_the_four_version_numbers_are_equal():
    import brutal_scholar
    version = (PLUGIN / "VERSION").read_text(encoding="utf-8").strip()
    plugin = _json(PLUGIN / ".claude-plugin" / "plugin.json")["version"]
    project = tomllib.loads((PLUGIN / "python" / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert version == plugin == project == brutal_scholar.__version__


def test_no_bin_folder_and_no_stray_manifest_files():
    assert not (PLUGIN / "bin").exists()
    assert [p.name for p in (PLUGIN / ".claude-plugin").iterdir()] == ["plugin.json"]


def test_readme_and_install_carry_the_promises():
    readme = (CODE / "README.md").read_text(encoding="utf-8")
    install = (CODE / "INSTALL.md").read_text(encoding="utf-8")
    for text in (readme, install):
        assert "claude plugin marketplace add tirth5828/brutal-scholar" in text
        assert "claude plugin install brutal-scholar@brutal-scholar-marketplace" in text
        assert "/brutal-scholar:setup" in text
        assert "claude plugin update brutal-scholar@brutal-scholar-marketplace" in text
        assert "uvx brutal-scholar" not in text and "pip install brutal-scholar" not in text
        assert "C:/Users" not in text and "C:\\Users" not in text
    # The clone route installs from inside the package folder (a path with a space breaks uv otherwise).
    assert ('cd "brutal-scholar/plugins/brutal-scholar/python" && '
            "uv tool install --python 3.12 --force -c constraints.txt .") in install
    assert ('Set-Location "brutal-scholar/plugins/brutal-scholar/python"; '
            "uv tool install --python 3.12 --force -c constraints.txt .") in install
    assert "Thank you to arXiv for use of its open access interoperability." in readme
    assert "OpenAlex (CC0), Crossref and dblp" in readme
