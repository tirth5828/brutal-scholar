"""The `brutal-scholar` command. CONTRACT FILE: owned by the lead; do not edit in a workstream.

One JSON object on stdout with `--json`:
    {"ok": true,  "command": ..., "version": ..., "data": {...}, "warnings": [...], "content_notice": ...}
    {"ok": false, "command": ..., "version": ..., "error": {"code", "message", "fix"}}
Progress goes to stderr. Exit codes: 0 ok, 1 runtime, 2 usage, 3 not set up, 4 index stale.

Each subcommand is a module in this package exposing `register(subparsers, common)`
and `run(args, ctx) -> dict`. Heavy imports stay inside `run`, so `doctor` works
even when a dependency is broken.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys

from .. import __version__
from ..errors import EXIT_OK, EXIT_RUNTIME, EXIT_USAGE, BSError
from ..hygiene import scrub
from ..safety import CONTENT_NOTICE

COMMANDS = ("version", "doctor", "config", "models", "scan", "ingest", "add", "entry",
            "quarantine", "resolve", "index", "search",
            # contracts-v2: the shared core, both paths, the board and the rest of v1
            "sources", "venue", "persona", "tournament", "review", "idea", "project", "experiment", "board",
            "demo", "submission", "collab",
            # contracts-v3: library extras
            "card", "graph", "watcher", "zotero", "mcp")


class Context:
    def __init__(self, args):
        self.args = args
        self.warnings: list[str] = []
        self._paths = None

    def paths(self):
        """The data folder (raises NotSetUp when there is none)."""
        if self._paths is None:
            from ..paths import resolve_data_dir
            self._paths = resolve_data_dir(getattr(self.args, "data_dir", None))
        return self._paths

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def progress(self, message: str) -> None:
        print(message, file=sys.stderr, flush=True)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


class _Usage(Exception):
    pass


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=argparse.SUPPRESS, help="the data folder (default: the configured one)")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print one JSON object")
    parser = _Parser(prog="brutal-scholar", parents=[common],
                     description="The library, search and ingest command behind the brutal-scholar plugin.")
    parser.add_argument("--version", dest="show_version", action="store_true", default=False,
                        help="print the version (the same as `brutal-scholar version`)")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    for name in COMMANDS:
        importlib.import_module(f"{__name__}.{name}").register(sub, common)
    return parser


def _emit(payload: dict, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
        return
    if payload["ok"]:
        sys.stdout.write(json.dumps(payload["data"], ensure_ascii=True, indent=2) + "\n")
        for w in payload.get("warnings", []):
            print("warning: " + w, file=sys.stderr)
    else:
        e = payload["error"]
        print(f"error [{e['code']}]: {e['message']}" + (f"\nfix: {e['fix']}" if e.get("fix") else ""), file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    scrub()      # before any third-party import: this command is key-free by construction
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    command = None
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        command = args.command
        if not command and getattr(args, "show_version", False):
            command = args.command = "version"           # `brutal-scholar --version` is `brutal-scholar version`
        if not command:
            raise _Usage("no command given; try `brutal-scholar --help`")
        ctx = Context(args)
        data = importlib.import_module(f"{__name__}.{command}").run(args, ctx)
        _emit({"ok": True, "command": command, "version": __version__, "data": data, "warnings": ctx.warnings,
               "content_notice": CONTENT_NOTICE}, as_json)
        return EXIT_OK
    except _Usage as exc:
        _emit({"ok": False, "command": command, "version": __version__,
               "error": {"code": "USAGE", "message": str(exc), "fix": "Run `brutal-scholar --help`."}}, as_json)
        return EXIT_USAGE
    except BSError as exc:
        _emit({"ok": False, "command": command, "version": __version__,
               "error": {"code": exc.code, "message": exc.message, "fix": exc.fix}}, as_json)
        return exc.exit_code
    except Exception as exc:  # last resort: still one JSON object, never a bare traceback on stdout
        _emit({"ok": False, "command": command, "version": __version__,
               "error": {"code": "INTERNAL", "message": f"{type(exc).__name__}: {exc}", "fix": ""}}, as_json)
        return EXIT_RUNTIME
