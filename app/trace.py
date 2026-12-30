"""What happened during one reply, read from the events table, with time, tokens and cost."""

from sqlite3 import Connection

from app.models import Model


class Trace(Model):
    turn_id: str


def of_turn(db: Connection, turn_id: str) -> Trace | None:
    """None if this visitor has no such turn."""
    raise NotImplementedError("PLAN task 4.2")
