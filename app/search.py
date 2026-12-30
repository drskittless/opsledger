"""Keyword search over the 11 policy files (SQLite FTS5, BM25)."""

from app.models import Section


def search(query: str, k: int = 4) -> list[Section]:
    raise NotImplementedError("PLAN task 2.2")


def all_sections() -> list[Section]:
    raise NotImplementedError("PLAN task 2.2")
