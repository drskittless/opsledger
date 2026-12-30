"""The agent loop, tool dispatch and citation check. Behaviour: docs/SPEC.md section 7."""

from sqlite3 import Connection

from app.models import TurnResult


def run_turn(db: Connection, ticket_id: int, user_text: str) -> TurnResult:
    raise NotImplementedError("PLAN task 2.6")
