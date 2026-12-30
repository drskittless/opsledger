"""The agent loop, tool dispatch and citation check. Behaviour: docs/SPEC.md section 7."""

from sqlite3 import Connection

from app.models import Provider, TurnResult


def run_turn(db: Connection, ticket_id: int, user_text: str, only: Provider | None = None) -> TurnResult:
    """One user message. With `only` set, use that provider and never fall back (live evals)."""
    raise NotImplementedError("PLAN task 2.6")
