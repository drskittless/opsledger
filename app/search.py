"""Keyword search over the 11 policy files (SQLite FTS5, BM25)."""

import re
import sqlite3
import threading
from pathlib import Path

from app.models import Section

POLICY_DIR = Path(__file__).resolve().parent.parent / "policies"
# Named one by one, so nothing else in the folder can ever be quoted as policy.
FILES = (
    "refund-policy.md",
    "restocking-fees.md",
    "addendum-2026-11.md",
    "warranty-and-defects.md",
    "account-tier-rules.md",
    "regional-exceptions.md",
    "cancellations.md",
    "shipping-and-sla.md",
    "fraud-escalation.md",
    "approvals-and-limits.md",
    "policy-precedence.md",
)
COMMON_WORDS = frozenset(
    "a about am an and any are as at be been but by can could d did do does for from get got had "
    "has have he here her his how i if in is it its ll m may me might my no not of on or our "
    "please re s she should so t that the their them there these they this those to ve was we "
    "were what when where which who why will with would you your".split()
)


def _load() -> list[Section]:
    sections = []
    for name in FILES:
        text = (POLICY_DIR / name).read_text(encoding="utf-8")
        doc = text.splitlines()[0].removeprefix("# ").strip()
        for block in re.split(r"^(?=##)", text, flags=re.MULTILINE):
            if match := re.match(r"### (\d+\.\d+) (.+)\n", block):
                sections.append(Section(doc=doc, section=match[1], heading=match[2].strip(),
                                        text=block[match.end():].strip(), score=0))
    return sections


def _index(sections: list[Section]) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("CREATE VIRTUAL TABLE policy USING fts5(doc, heading, body, tokenize='porter unicode61')")
    db.executemany("INSERT INTO policy (rowid, doc, heading, body) VALUES (?, ?, ?, ?)",
                   [(i, s.doc, s.heading, s.text) for i, s in enumerate(sections)])
    return db


# Built once on import. The lock lets several threads share the one connection.
_SECTIONS = _load()
_DB = _index(_SECTIONS)
_LOCK = threading.Lock()


def search(query: str, k: int = 4) -> list[Section]:
    # Only letters and digits survive, each one quoted, so no input is read as FTS5 syntax.
    words = [w for w in re.findall(r"\w+", query.lower()) if w not in COMMON_WORDS]
    if not words:
        return []
    match = " OR ".join(f'"{w}"' for w in dict.fromkeys(words))
    with _LOCK:
        rows = _DB.execute(
            # bm25 weights: document name, heading, body. It is negative: lower is better.
            "SELECT rowid, -bm25(policy, 2.0, 3.0, 1.0) AS score FROM policy "
            "WHERE policy MATCH ? ORDER BY score DESC, rowid LIMIT ?",
            (match, k),
        ).fetchall()
    return [_SECTIONS[i].model_copy(update={"score": score}) for i, score in rows]


def all_sections() -> list[Section]:
    return list(_SECTIONS)
