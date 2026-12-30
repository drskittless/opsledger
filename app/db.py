"""SQLite connections, transactions and the shared reads."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.models import OrderFacts

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path: Path) -> sqlite3.Connection:
    """Open an existing file. mode=rw stops SQLite from quietly creating an empty one."""
    db = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=rw",
        uri=True,
        timeout=5,
        isolation_level=None,     # we start transactions ourselves, in transaction()
        check_same_thread=False,  # FastAPI may move one request between threads
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def path_of(db: sqlite3.Connection) -> Path:
    """The file behind a connection, so provider.py can open its own."""
    return Path(db.execute("PRAGMA database_list").fetchone()["file"])


@contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[None]:
    """All or nothing. IMMEDIATE takes the write lock first, so what we read can't change under us."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


def now() -> str:
    """The real time, for records and approval expiry. Policy dates use models.TODAY."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def order_facts(db: sqlite3.Connection, order_id: str) -> OrderFacts | None:
    """What the rules engine may look at, or None if there is no such order."""
    row = db.execute(
        """
        SELECT o.id AS order_id, o.placed_on, o.total_paise, a.tier, s.region,
               a.on_hold AS account_on_hold, o.on_hold AS order_on_hold,
               s.status AS shipment_status, s.delivered_on,
               EXISTS (SELECT 1 FROM inspections i
                       WHERE i.order_id = o.id AND i.result = 'defect_verified') AS defect_verified,
               (SELECT r.status FROM refunds r
                WHERE r.order_id = o.id AND r.status <> 'failed') AS live_refund
        FROM orders o
        JOIN accounts a ON a.id = o.account_id
        JOIN shipments s ON s.order_id = o.id
        WHERE o.id = ?
        """,
        (order_id,),
    ).fetchone()
    return OrderFacts(**dict(row)) if row else None
