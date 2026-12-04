"""The one way out to the network, and the one privacy gate. WORKSTREAM C owns this file.

Phase 0 holds only the gate. Workstream C builds the transport: per-host pacing
kept in a locked state file (so separate runs still respect arXiv's 1 request per
3 seconds and the OpenAlex daily budget), retry with backoff, an on-disk cache,
and one outbound-log line per request. It never reads the environment.
"""
from __future__ import annotations

from .config import Config
from .model import Entry, Probe


def may_lookup(subject: Entry | Probe, config: Config) -> bool:
    """May this item's metadata be looked up online?

    Never for a draft (unpublished work), an unsure or personal file, or when the
    researcher has switched sources off. Every caller of a source asks here first.
    """
    if config.offline:
        return False
    if isinstance(subject, Probe):
        return subject.verdict == "paper"
    return subject.kind != "draft" and not subject.merged_into
