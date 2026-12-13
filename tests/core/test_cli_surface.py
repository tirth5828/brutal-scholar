"""The contracts-v2 command surface: every new subcommand parses, and a stub says it is not built."""
import pytest

from brutal_scholar.cli import COMMANDS, main

NEW = ("sources", "venue", "persona", "tournament", "review", "idea", "project", "experiment", "board",
       "demo", "submission", "collab", "card", "graph", "watcher", "zotero", "mcp")

CALLS = [
    "sources search attention --source openalex --source arxiv -k 5 --year 2019-2023 --purpose r1 --embargo",
    "sources refs W123 -k 3", "sources cites 10.1/x", "sources get 1706.03762", "sources fetch 1706.03762",
    "sources budget",
    "venue refresh --force", "venue find neurips", "venue show neurips --year 2026",
    "venue accepted iclr --year 2025 -k 5 --as-leads", "venue brief iclr --year 2026 --track main",
    "venue filter --within-days 90 --rank-floor A --ccf-floor B --virtual --field AI",
    "venue watch add iclr --year 2027", "venue watch list", "venue watch check --days 14",
    "venue watch set iclr --year 2027 --date camera_ready=2027-03-01 --source https://x",
    "persona list --panel review", "persona show historian", "persona panel --panel ideas --skip historian",
    "persona set-model historian haiku", "persona cap 4", "persona add advisor --from -",
    "tournament new d --candidates c.json", "tournament pair d", "tournament record d --from -",
    "tournament standings d",
    "review start --draft d.pdf --pdf d.pdf --latex src --venue iclr --year 2026 --track main --embargo",
    "review status r", "review integrity r", "review list --draft x", "review assemble r",
    "idea capture hello --via shortcut", "idea inbox", "idea intake f.md", "idea intake --text -",
    "idea list --state seed", "idea show idea-0001",
    "idea set idea-0001 --state parked --revisit 2027-01-01 --reason r --project p --mode quick",
    "idea stage idea-0001 intake --done", "idea next idea-0001", "idea similar idea-0001 -k 3",
    "idea vocab -n 50", "idea queue", "idea morning --date 2026-12-14",
    "project new p --title T --venue iclr:2027 --deadline 2027-01-01 --team t --folder f --stage writing",
    "project list", "project show p", "project set p --stage writing --pin 1 --wait w --block b",
    "project link p --entry e-123",
    "experiment add p --title T --supports c1 --depends exp-0001 --gpu A100:4 --hours 10 --memory-gb 80 "
    "--storage-gb 100 --start 2027-01-01 --end 2027-01-05",
    "experiment list --project p", "experiment show exp-0001", "experiment set exp-0001 --status done",
    "experiment schedule p", "experiment ics p -o x.ics",
    "board build --out o",
    "demo install d --no-fetch",
    "submission start d.pdf --venue iclr --year 2027", "submission check s", "submission build s --override",
    "collab team add t --name T --project p", "collab team list", "collab person add a@b.c --name A --team t",
    "collab sent --limit 5", "collab log-send --from -",
    "card queue -n 5", "card budget", "card save e-1 --from -", "card show e-1",
    "graph refs e-1 --refresh", "graph cited-by e-1 -k 10", "graph among e-1",
    "watcher run --once --dry-run", "watcher status",
    "zotero status", "zotero import --collection ABC --limit 5 --dry-run",
    "mcp serve", "mcp config",
]


def test_every_new_subcommand_is_registered():
    assert set(NEW) <= set(COMMANDS)


@pytest.mark.parametrize("line", CALLS)
def test_the_surface_parses(line):
    from brutal_scholar.cli import build_parser
    args = build_parser().parse_args(line.split())
    assert args.command == line.split()[0]


def test_an_unbuilt_action_says_so_in_one_json_object(capsys):
    import json
    from brutal_scholar.cli import _stub  # noqa: F401  (the helper exists for every stub)
    code = main(["board", "build", "--json"])
    out = json.loads(capsys.readouterr().out)
    if code != 0:            # still a stub
        assert out["ok"] is False and out["error"]["code"] in ("NOT_IMPLEMENTED", "NOT_SET_UP")


def test_version_flag_prints_the_same_as_the_version_command(capsys):
    from brutal_scholar import __version__
    for argv in (["--version"], ["--version", "--json"], ["--json", "--version"]):
        assert main(argv) == 0
        flag = capsys.readouterr().out
        assert main(["version", *[a for a in argv if a == "--json"]]) == 0
        assert flag == capsys.readouterr().out and __version__ in flag
    assert main(["--json", "--version"]) == 0
    payload = __import__("json").loads(capsys.readouterr().out)
    assert payload["ok"] and payload["command"] == "version" and payload["data"] == {"version": __version__}
