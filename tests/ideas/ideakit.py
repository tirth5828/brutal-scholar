"""Helpers shared by the idea bank tests (imported as `ideakit`)."""
from datetime import datetime, timezone


def at(text: str) -> datetime:
    """An aware UTC time from 'YYYY-MM-DDTHH:MM'."""
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
