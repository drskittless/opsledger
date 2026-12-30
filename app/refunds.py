"""Approvals, refund steps, recovery and compensation. Behaviour: docs/SPEC.md section 6.

The caller holds sandbox.lock() around approve, check_again and recover.
Commit before every provider call: the provider writes on its own connection.
"""

from sqlite3 import Connection

from app.models import Approval, Decision, Refund


def propose(db: Connection, ticket_id: int, order_id: str) -> Approval | Decision:
    """Open an approval, replacing any open one. Returns the Decision if it isn't a refund."""
    raise NotImplementedError("PLAN task 2.5")


def approve(db: Connection, approval_id: int) -> Refund:
    """Only the approve route calls this. Raises ApprovalClosed if it can't be used."""
    raise NotImplementedError("PLAN task 2.5")


def reject(db: Connection, approval_id: int) -> Approval:
    raise NotImplementedError("PLAN task 2.5")


def void_open(db: Connection, reason: str) -> Approval | None:
    """Close the open approval because the request changed."""
    raise NotImplementedError("PLAN task 2.5")


def check_again(db: Connection, refund_id: int) -> Refund:
    raise NotImplementedError("PLAN task 2.5")


def recover(db: Connection) -> list[Refund]:
    """Finish refunds that a crash interrupted. Returns the ones it changed."""
    raise NotImplementedError("PLAN task 2.5")
