"""The data folder's config. CONTRACT FILE: owned by the lead.

Written by setup into <data>/config.json. Holds no secrets.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

from .fsutil import read_json, write_json_atomic
from .paths import DataPaths

CONFIG_SCHEMA = 1


@dataclass
class AuthorIdentity:
    names: list[str] = field(default_factory=list)   # every spelling the researcher publishes under
    orcid: str | None = None
    openalex: str | None = None
    dblp: str | None = None


@dataclass
class Config:
    schema: int = CONFIG_SCHEMA
    paper_folders: list[str] = field(default_factory=list)
    bib_files: list[str] = field(default_factory=list)   # local BibTeX (.bib or .bib.gz), read offline
    author: AuthorIdentity = field(default_factory=AuthorIdentity)
    field_of_study: str = ""
    offline: bool = False                                # never contact a source
    lead_archive_days: int = 90
    openalex_daily_searches: int = 80                    # stay under the anonymous budget
    embed_threads: int | None = None                     # threads for the embedding model; None: all cores.
                                                         # BRUTAL_SCHOLAR_EMBED_THREADS and --threads win over it

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Config":
        d = dict(d or {})
        names = {f.name for f in fields(cls)}
        kw = {k: v for k, v in d.items() if k in names}
        a = kw.get("author")
        if isinstance(a, dict):
            an = {f.name for f in fields(AuthorIdentity)}
            kw["author"] = AuthorIdentity(**{k: v for k, v in a.items() if k in an})
        return cls(**kw)


def load_config(paths: DataPaths) -> Config:
    return Config.from_dict(read_json(paths.config, default=None))


def save_config(paths: DataPaths, config: Config) -> None:
    write_json_atomic(paths.config, config.to_dict())
