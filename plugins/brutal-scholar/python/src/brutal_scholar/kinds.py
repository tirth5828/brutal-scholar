"""Which kind is an entry? WORKSTREAM B owns this file.

Author identity (the researcher's IDs and every name spelling they publish under)
decides own paper versus draft. A match by name alone is never assumed: it comes
back unconfirmed, for the researcher to confirm.
"""
from __future__ import annotations

from .config import AuthorIdentity
from .model import Author, Kind


def decide_kind(authors: list[Author], *, has_public_record: bool, identity: AuthorIdentity,
                is_latex_project: bool = False) -> tuple[Kind, bool]:
    """Return (kind, confirmed). Phase 0: everything is a reference."""
    return "reference", True
