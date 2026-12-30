"""Builds seed.db, the read-only starting point that every visitor's copy is made from.

Gate 1 holds three sample orders. PLAN task 2.3 adds the rest of docs/SPEC.md section 5.
"""

import os
import sqlite3
from pathlib import Path

from app.db import SCHEMA

ACCOUNTS = [
    # id, name, email, tier
    ("ACC-0001", "Asha Menon", "asha.menon@example.com", "standard"),
    ("ACC-0002", "Rohan Das", "rohan.das@example.com", "standard"),
    ("ACC-0003", "Meera Iyer", "meera.iyer@example.com", "standard"),
]
ORDERS = [
    # id, account, item, placed on, total in paise
    ("ORD-1001", "ACC-0001", "Wireless earbuds", "2026-12-15", 499900),
    ("ORD-1002", "ACC-0002", "Air fryer", "2026-11-12", 800000),
    ("ORD-1003", "ACC-0003", "Air fryer", "2026-11-20", 800000),
]
SHIPMENTS = [
    # id, order, carrier, region, status, delivered on
    ("SHP-1001", "ORD-1001", "BlueArc", "standard", "delivered", "2026-12-20"),
    ("SHP-1002", "ORD-1002", "BlueArc", "standard", "delivered", "2026-12-10"),
    ("SHP-1003", "ORD-1003", "SwiftRoad", "standard", "delivered", "2026-12-10"),
]


def build(path: Path) -> None:
    """Write a complete new file, then swap it in, so nobody can copy a half-built one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".building")
    temporary.unlink(missing_ok=True)
    db = sqlite3.connect(temporary)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        db.executemany("INSERT INTO accounts (id, name, email, tier) VALUES (?, ?, ?, ?)", ACCOUNTS)
        db.executemany("INSERT INTO orders (id, account_id, item, placed_on, total_paise)"
                       " VALUES (?, ?, ?, ?, ?)", ORDERS)
        db.executemany("INSERT INTO shipments (id, order_id, carrier, region, status, delivered_on)"
                       " VALUES (?, ?, ?, ?, ?, ?)", SHIPMENTS)
        db.commit()
    finally:
        db.close()
    os.replace(temporary, path)
