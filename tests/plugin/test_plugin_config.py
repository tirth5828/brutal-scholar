"""config init | show | set | set-author | add-folder | add-bib."""
import json
import shutil

import pytest

from brutal_scholar import doctor
from brutal_scholar.paths import pointer_file


@pytest.fixture
def outside(tmp_path):
    """A temp folder that is not inside any git working tree or plugin folder."""
    if doctor.git_root_above(tmp_path / "x") is not None or doctor.plugin_dir_at_or_above(tmp_path) is not None:
        pytest.skip("the temp folder is inside a git working tree on this machine")
    return tmp_path


# -- init --------------------------------------------------------------------------------------

def test_init_creates_the_layout_the_config_and_the_pointer(cli, outside):
    root = outside / "my-data"
    code, out = cli("config", "init", "--data-dir", root, data=False)
    assert code == 0, out
    assert out["data"]["created"] is True and out["data"]["data_dir"] == str(root.resolve()).replace("\\", "/")
    for name in ("library", "state", "logs", "index", ".cache", "config.json", ".gitignore"):
        assert (root / name).exists(), name
    assert json.loads(pointer_file().read_text(encoding="utf-8"))["data_dir"] == out["data"]["data_dir"]
    assert "git" not in out["data"] and not (root / ".git").exists(), "git runs only with --git"
    code, out = cli("config", "show", data=False)
    assert code == 0 and out["data"]["data_dir"].endswith("/my-data")


def test_init_without_pointer_leaves_the_app_home_alone(cli, outside):
    code, out = cli("config", "init", "--data-dir", outside / "d", "--no-pointer", data=False)
    assert code == 0 and not pointer_file().exists() and "pointer" not in out["data"]
    assert cli("config", "show", data=False)[0] == 3


def test_init_refuses_a_folder_inside_a_git_working_tree(cli, tmp_path):
    repo = tmp_path / "code-repo"
    (repo / ".git").mkdir(parents=True)
    target = repo / "notes" / "data"
    code, out = cli("config", "init", "--data-dir", target, data=False)
    assert code == 2 and out["error"]["code"] == "DATA_DIR_IN_REPO"
    assert "code-repo" in out["error"]["message"] and out["error"]["fix"]
    assert not target.exists() and not pointer_file().exists()


def test_init_refuses_a_folder_inside_a_worktree(cli, tmp_path):
    tree = tmp_path / "worktree"
    tree.mkdir()
    (tree / ".git").write_text("gitdir: somewhere/else\n", encoding="utf-8")
    code, out = cli("config", "init", "--data-dir", tree / "data", data=False)
    assert code == 2 and out["error"]["code"] == "DATA_DIR_IN_REPO"


def test_init_refuses_the_plugin_folder(cli, tmp_path):
    plugin = tmp_path / "plugins" / "brutal-scholar"
    (plugin / ".claude-plugin").mkdir(parents=True)
    for target in (plugin, plugin / "data"):
        code, out = cli("config", "init", "--data-dir", target, data=False)
        assert code == 2 and out["error"]["code"] == "DATA_DIR_IN_PLUGIN", out
    assert not (plugin / "data").exists() and not (plugin / "library").exists()


def test_init_is_safe_to_rerun(cli, outside):
    root = outside / "d"
    papers, more = outside / "papers", outside / "more"
    papers.mkdir()
    more.mkdir()
    assert cli("config", "init", "--data-dir", root, "--paper-folder", papers, data=False)[0] == 0
    assert cli("config", "set-author", "--name", "Ada Lovelace", data=False)[0] == 0
    (root / "library" / "kept").mkdir()
    code, out = cli("config", "init", "--data-dir", root, "--paper-folder", papers, "--paper-folder", more,
                    data=False)
    assert code == 0 and out["data"]["created"] is False
    cfg = out["data"]["config"]
    assert [p.rsplit("/", 1)[1] for p in cfg["paper_folders"]] == ["papers", "more"]
    assert cfg["author"]["names"] == ["Ada Lovelace"]
    assert (root / "library" / "kept").is_dir() and "previous_data_dir" not in out["data"]


def test_init_at_a_new_place_says_where_the_old_one_was(cli, outside):
    assert cli("config", "init", "--data-dir", outside / "one", data=False)[0] == 0
    code, out = cli("config", "init", "--data-dir", outside / "two", data=False)
    assert code == 0 and out["data"]["previous_data_dir"].endswith("/one")
    assert any("Nothing was moved" in w for w in out["warnings"]) and (outside / "one" / "config.json").exists()


def test_init_with_git_but_no_git_on_path_warns_and_still_sets_up(cli, outside, monkeypatch):
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "git" else real(name, *a, **k))
    code, out = cli("config", "init", "--data-dir", outside / "d", "--git", data=False)
    assert code == 0 and out["data"]["git"] == "missing"
    assert any("git is not on PATH" in w for w in out["warnings"])
    assert (outside / "d" / "config.json").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_init_with_git_makes_the_data_folder_a_repository(cli, outside):
    code, out = cli("config", "init", "--data-dir", outside / "d", "--git", data=False)
    assert code == 0 and out["data"]["git"] == "created" and (outside / "d" / ".git").exists()
    code, out = cli("config", "init", "--data-dir", outside / "d", "--git", data=False)
    assert code == 0 and out["data"]["git"] == "present"
    # Its own repository does not make the data folder "inside a git working tree".
    result = doctor.run_checks(doctor.Probes(import_version=lambda m, d: "1"), data_dir=str(outside / "d"))
    checks = {c["id"]: c for c in result["checks"]}
    assert checks["data-folder-in-repo"]["status"] == "pass"


# -- show and set ------------------------------------------------------------------------------

def test_everything_but_init_needs_a_data_folder(cli):
    for argv in (("config", "show"), ("config", "set", "offline", "true"), ("config", "set-author", "--name", "A"),
                 ("config", "add-folder", "."), ("config", "add-bib", "x.bib")):
        code, out = cli(*argv, data=False)
        assert code == 3 and out["error"]["code"] == "NOT_SET_UP", argv


def test_set_scalars(cli):
    assert cli("config", "set", "offline", "true")[1]["data"] == {"set": {"offline": True}}
    assert cli("config", "set", "offline", "no")[1]["data"] == {"set": {"offline": False}}
    assert cli("config", "set", "openalex_daily_searches", "40")[1]["data"] == {"set": {"openalex_daily_searches": 40}}
    assert cli("config", "set", "field_of_study", "computational linguistics")[0] == 0
    cfg = cli("config", "show")[1]["data"]["config"]
    assert cfg["offline"] is False and cfg["openalex_daily_searches"] == 40
    assert cfg["field_of_study"] == "computational linguistics"


@pytest.mark.parametrize("key,value", [("openalex_daily_searches", "many"), ("offline", "maybe"),
                                       ("paper_folders", "x"), ("author", "x"), ("no_such_key", "1"),
                                       ("schema", "2")])
def test_set_refuses_what_it_cannot_set(cli, key, value):
    code, out = cli("config", "set", key, value)
    assert code == 2 and out["error"]["code"] == "USAGE" and out["error"]["fix"]


# -- set-author --------------------------------------------------------------------------------

def test_set_author_round_trip(cli):
    code, out = cli("config", "set-author", "--name", "Ada Lovelace", "--name", "A. A.  Lovelace",
                    "--orcid", "https://orcid.org/0000-0002-1825-0097", "--openalex", "a5023888391",
                    "--dblp", "https://dblp.org/pid/65/9612.html")
    assert code == 0, out
    expected = {"names": ["Ada Lovelace", "A. A. Lovelace"], "orcid": "0000-0002-1825-0097",
                "openalex": "A5023888391", "dblp": "65/9612"}
    assert out["data"]["author"] == expected
    assert cli("config", "show")[1]["data"]["config"]["author"] == expected

    from brutal_scholar.config import load_config
    from brutal_scholar.paths import resolve_data_dir
    author = load_config(resolve_data_dir(cli("config", "show")[1]["data"]["data_dir"])).author
    assert author.names == expected["names"] and author.orcid == expected["orcid"]


def test_set_author_changes_only_what_is_passed(cli):
    cli("config", "set-author", "--name", "Ada Lovelace", "--orcid", "0000-0002-1825-0097")
    code, out = cli("config", "set-author", "--name", "Ada King")
    assert out["data"]["author"]["names"] == ["Ada King"], "--name replaces the stored spellings"
    assert out["data"]["author"]["orcid"] == "0000-0002-1825-0097"
    code, out = cli("config", "set-author", "--orcid", "")
    assert code == 0 and out["data"]["author"]["orcid"] is None
    assert out["data"]["author"]["names"] == ["Ada King"]


@pytest.mark.parametrize("argv", [(), ("--orcid", "1234"), ("--openalex", "W123"), ("--name", "  ")])
def test_set_author_refuses_bad_input(cli, argv):
    cli("config", "set-author", "--name", "Ada Lovelace")
    code, out = cli("config", "set-author", *argv)
    assert code == 2 and out["error"]["fix"]
    assert cli("config", "show")[1]["data"]["config"]["author"]["names"] == ["Ada Lovelace"]


# -- add-folder and add-bib --------------------------------------------------------------------

def test_add_folder(cli, tmp_path, data_dir):
    papers = tmp_path / "papers"
    papers.mkdir()
    code, out = cli("config", "add-folder", papers)
    assert code == 0 and out["data"]["added"] is True
    assert out["data"]["paper_folders"] == [str(papers.resolve()).replace("\\", "/")]
    code, out = cli("config", "add-folder", papers)
    assert code == 0 and out["data"]["added"] is False and len(out["data"]["paper_folders"]) == 1
    assert cli("config", "add-folder", tmp_path / "missing")[0] == 2
    for inside in (data_dir, data_dir / "library"):
        inside.mkdir(exist_ok=True)
        code, out = cli("config", "add-folder", inside)
        assert code == 2 and "data folder" in out["error"]["message"]
    assert len(cli("config", "show")[1]["data"]["config"]["paper_folders"]) == 1


def test_add_bib(cli, tmp_path):
    bib, gz, other = tmp_path / "refs.bib", tmp_path / "anthology.bib.gz", tmp_path / "notes.txt"
    for f in (bib, gz, other):
        f.write_bytes(b"")
    assert cli("config", "add-bib", bib)[1]["data"]["added"] is True
    assert cli("config", "add-bib", gz)[1]["data"]["added"] is True
    code, out = cli("config", "add-bib", bib)
    assert code == 0 and out["data"]["added"] is False and len(out["data"]["bib_files"]) == 2
    assert cli("config", "add-bib", other)[0] == 2
    assert cli("config", "add-bib", tmp_path / "missing.bib")[0] == 2
    assert cli("config", "add-bib", tmp_path)[0] == 2


def test_configured_folders_are_what_ingest_scans(cli, tmp_path):
    from helpers.pdfgen import PAPERS, make_paper
    make_paper(tmp_path / "pdfs" / "zebra.pdf", **PAPERS["zebra"])
    assert cli("config", "add-folder", tmp_path / "pdfs")[0] == 0
    code, out = cli("ingest", "--offline")
    assert code == 0 and out["data"]["new"] == 1
