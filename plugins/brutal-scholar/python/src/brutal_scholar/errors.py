"""Errors the command reports. Each carries a code, a message and a fix."""
from __future__ import annotations

EXIT_OK, EXIT_RUNTIME, EXIT_USAGE, EXIT_NOT_SET_UP, EXIT_INDEX_STALE = 0, 1, 2, 3, 4


class BSError(Exception):
    code = "ERROR"
    exit_code = EXIT_RUNTIME

    def __init__(self, message: str, fix: str = "", code: str | None = None):
        super().__init__(message)
        self.message = message
        self.fix = fix
        if code:
            self.code = code


class UsageError(BSError):
    code = "USAGE"
    exit_code = EXIT_USAGE


class NotSetUp(BSError):
    code = "NOT_SET_UP"
    exit_code = EXIT_NOT_SET_UP

    def __init__(self, message: str = "No data folder is configured.",
                 fix: str = "Run /brutal-scholar:setup (or `brutal-scholar config init --data-dir <folder>`)."):
        super().__init__(message, fix)


class IndexStale(BSError):
    code = "INDEX_STALE"
    exit_code = EXIT_INDEX_STALE

    def __init__(self, message: str = "The search index is missing or was built with a different model or recipe.",
                 fix: str = "Run `brutal-scholar index sync`."):
        super().__init__(message, fix)


class NotFound(BSError):
    code = "NOT_FOUND"


class NotImplementedYet(BSError):
    code = "NOT_IMPLEMENTED"
