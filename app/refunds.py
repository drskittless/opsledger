"""Approvals, refund steps, recovery and compensation. Behaviour: docs/SPEC.md section 6.

The caller holds sandbox.lock() around approve, check_again and recover.
Commit before every provider call: the provider writes on its own connection.
"""

import json
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from hashlib import sha256
from sqlite3 import Connection, Row

from app import models, provider, rules
from app.db import now, order_facts, transaction
from app.models import Approval, ApprovalClosed, Decision, OrderFacts, ProviderReply, Refund

APPROVAL_MINUTES = 15
MAX_ATTEMPTS = 3       # payment requests per refund, and status checks per round
BACKOFF_SECONDS = 0.2  # the wait grows by this much each time. Tests set it to 0


# --- Approvals --------------------------------------------------------------

def propose(db: Connection, ticket_id: int, order_id: str) -> Approval | Decision:
    """Open an approval, replacing any open one. Returns the Decision if it isn't a refund."""
    with transaction(db):
        facts = order_facts(db, order_id)
        if facts is None:
            raise LookupError(f"There is no order {order_id}.")
        decision = rules.evaluate(facts, models.TODAY)
        _void_open(db, "Replaced by a newer request.")
        if decision.outcome != "refund":
            return decision
        created = now()
        expires = datetime.fromisoformat(created) + timedelta(minutes=APPROVAL_MINUTES)
        approval_id = db.execute(
            "INSERT INTO approvals (ticket_id, order_id, action, amount_paise, rules_version, fingerprint,"
            " decision, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ticket_id, order_id, decision.action, decision.amount_paise, decision.rules_version,
             _fingerprint(facts), decision.model_dump_json(), created, expires.isoformat())).lastrowid
        _log(db, "approval", {"id": approval_id, "status": "open", "amount_paise": decision.amount_paise},
             ticket_id=ticket_id)
        return _approval(db, approval_id)


def approve(db: Connection, approval_id: int) -> Refund:
    """Only the approve route calls this. Raises ApprovalClosed if it can't be used."""
    with transaction(db):
        row = db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if row is None:
            raise ApprovalClosed("This approval does not exist.")
        if row["status"] == "used":  # a second click gets the same refund
            refund = db.execute("SELECT id FROM refunds WHERE approval_id = ?", (approval_id,)).fetchone()
            return _refund(db, refund["id"])
        if row["status"] != "open":
            raise ApprovalClosed(f"This approval was {row['status']}. {row['closed_reason']}")

        facts = order_facts(db, row["order_id"])
        decision = rules.evaluate(facts, models.TODAY)
        problem = _problem(row, facts, decision)
        if problem:
            _close(db, approval_id, "voided", problem)
        else:
            _close(db, approval_id, "used", None)
            refund_id = db.execute(
                "INSERT INTO refunds (order_id, approval_id, idempotency_key, action, amount_paise, status,"
                " step, shipment_was, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'pending', 'created', ?, ?, ?)",
                # One key per approval, so no path can ever send this refund under a second key.
                (row["order_id"], approval_id, f"approval-{approval_id}", decision.action, decision.amount_paise,
                 facts.shipment_status if decision.action == "cancel_and_refund" else None,
                 now(), now())).lastrowid
    if problem:  # raised out here, because raising inside would roll the void back
        raise ApprovalClosed(problem)
    return _run(db, refund_id, "created")


def reject(db: Connection, approval_id: int) -> Approval:
    with transaction(db):
        approval = _approval(db, approval_id)
        if approval is None:
            raise ApprovalClosed("This approval does not exist.")
        if approval.status == "rejected":  # a second click changes nothing
            return approval
        if approval.status != "open":
            raise ApprovalClosed(f"This approval was already {approval.status}, so it can't be rejected.")
        return _close(db, approval_id, "rejected", "Rejected by the team member.")


def void_open(db: Connection, reason: str) -> Approval | None:
    """Close the open approval because the request changed."""
    with transaction(db):
        return _void_open(db, reason)


def _void_open(db: Connection, reason: str) -> Approval | None:
    row = db.execute("SELECT id FROM approvals WHERE status = 'open'").fetchone()
    return _close(db, row["id"], "voided", reason) if row else None


def _close(db: Connection, approval_id: int, status: str, reason: str | None) -> Approval:
    db.execute("UPDATE approvals SET status = ?, closed_reason = ? WHERE id = ?", (status, reason, approval_id))
    approval = _approval(db, approval_id)
    _log(db, "approval", {"id": approval_id, "status": status, "reason": reason}, ticket_id=approval.ticket_id)
    return approval


def _problem(row: Row, facts: OrderFacts, decision: Decision) -> str | None:
    """Why this approval no longer matches what the person was shown, if it doesn't."""
    if now() >= row["expires_at"]:
        return f"This approval expired after {APPROVAL_MINUTES} minutes. Ask for the refund again."
    if decision.rules_version != row["rules_version"]:
        changed = "The policy rules changed"
    elif _fingerprint(facts) != row["fingerprint"]:
        changed = "The order's details changed"
    elif (decision != Decision.model_validate_json(row["decision"])
          or (decision.action, decision.amount_paise) != (row["action"], row["amount_paise"])):
        changed = "The decision changed"
    else:
        return None
    return f"{changed} after this approval was opened, so nothing was refunded. Ask for the refund again."


def _fingerprint(facts: OrderFacts) -> str:
    """Pydantic writes fields in the order they are declared, so equal facts give equal hashes."""
    return sha256(facts.model_dump_json().encode()).hexdigest()


def _approval(db: Connection, approval_id: int) -> Approval | None:
    row = db.execute("SELECT id, ticket_id, order_id, decision, status, closed_reason, expires_at"
                     " FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    return Approval(**{**dict(row), "decision": Decision.model_validate_json(row["decision"])}) if row else None


# --- Refund steps -----------------------------------------------------------

def check_again(db: Connection, refund_id: int) -> Refund:
    refund = _refund(db, refund_id)
    # Wherever it stopped, asking for the payment's status first is always safe.
    return _run(db, refund_id, "pay_sent") if refund.status == "unknown" else refund


def recover(db: Connection) -> list[Refund]:
    """Finish refunds that a crash interrupted. Returns the ones it changed."""
    rows = db.execute("SELECT id, step FROM refunds WHERE status = 'pending'").fetchall()
    return [_run(db, row["id"], row["step"]) for row in rows]


def _run(db: Connection, refund_id: int, step: str | None) -> Refund:
    """Carry on from a saved step. Each function does its work and names the next step, or None to stop."""
    while step:
        step = _NEXT[step](db, _row(db, refund_id))
    return _refund(db, refund_id)


def _start(db: Connection, refund: Row) -> str | None:
    return _cancel(db, refund) if refund["action"] == "cancel_and_refund" else _pay(db, refund)


def _cancel(db: Connection, refund: Row) -> str | None:
    _save(db, refund, step="cancel_sent")
    if _call(db, refund, provider.cancel_shipment).result != "ok":
        return _settle(db, refund, "failed", "The shipment could not be cancelled, so no payment was sent. "
                                             "A person must check the shipment.", escalate=True)
    _save(db, refund, step="cancel_done")
    return "cancel_done"


def _pay(db: Connection, refund: Row) -> str | None:
    for attempt in range(refund["attempts"] + 1, MAX_ATTEMPTS + 1):
        _wait(attempt)
        _save(db, refund, step="pay_sent", attempts=attempt)
        reply = _call(db, refund, provider.pay, refund["idempotency_key"], refund["amount_paise"])
        if reply.payment == "paid":
            return _settle(db, refund, "succeeded")
        if reply.result == "timeout":
            return "pay_sent"  # it may have been paid, so check before sending again
        if reply.result == "refused":
            break  # sending the same request again can't help
    return "void_sent"


def _check_payment(db: Connection, refund: Row) -> str | None:
    """A payment request went out and we don't know what became of it. Never resend first."""
    for check in range(1, MAX_ATTEMPTS + 1):
        _wait(check)
        reply = _call(db, refund, provider.payment_status, refund["idempotency_key"])
        if reply.payment == "paid":
            return _settle(db, refund, "succeeded")
        if reply.payment == "voided":
            _save(db, refund, step="void_done")
            return "void_done"
        if reply.payment == "not_found":
            return _pay(db, refund)
    return _settle(db, refund, "unknown", "The payment company did not answer, so we don't know if the refund "
                                          "was paid. Nothing more is sent until its status is known.", escalate=True)


def _void(db: Connection, refund: Row) -> str | None:
    """A delayed payment request could still land, so make sure the key can never pay before undoing anything."""
    _save(db, refund, step="void_sent")
    reply = _call(db, refund, provider.void_payment, refund["idempotency_key"])
    if reply.payment == "paid":
        return _settle(db, refund, "succeeded")
    if reply.payment == "voided":
        _save(db, refund, step="void_done")
        return "void_done"
    return _settle(db, refund, "unknown", "The payment did not go through, but the payment company has not confirmed "
                                          "that it is stopped, so it could still be paid.", escalate=True)


def _undo(db: Connection, refund: Row) -> str | None:
    """Only reached once the key is confirmed void."""
    failed = "The payment could not be made and has been stopped, so no money was sent."
    if refund["action"] == "refund":
        return _settle(db, refund, "failed", failed)
    _save(db, refund, step="reinstate_sent")
    if _call(db, refund, provider.reinstate_shipment).result != "ok":
        return _settle(db, refund, "failed", f"{failed} The shipment could not be reinstated, "
                                             "so a person must sort it out.", escalate=True)
    return _settle(db, refund, "failed", f"{failed} The shipment was reinstated.")


# What to do when a refund is found at each saved step. A "_sent" step may or may not have reached the
# company: repeating a cancel, void or reinstate is harmless, but a payment is checked first.
_NEXT: dict[str, Callable[[Connection, Row], str | None]] = {
    "created": _start,
    "cancel_sent": _cancel,
    "cancel_done": _pay,
    "pay_sent": _check_payment,
    "void_sent": _void,
    "void_done": _undo,
    "reinstate_sent": _undo,
}


def _settle(db: Connection, refund: Row, status: str, reason: str | None = None, escalate: bool = False) -> None:
    """Record the result, the order, the escalation and the message together, so a crash can't separate them."""
    with transaction(db):
        if status == "unknown":  # keep the step: it shows where we stopped
            _save(db, refund, status=status, reason=reason)
        else:
            _save(db, refund, status=status, reason=reason, step="done")
            db.execute("UPDATE escalations SET status = 'resolved', resolved_at = ?"
                       " WHERE refund_id = ? AND status = 'open'", (now(), refund["id"]))
        if status == "succeeded":
            db.execute("UPDATE orders SET status = ? WHERE id = ?",
                       ("cancelled" if refund["action"] == "cancel_and_refund" else "refunded", refund["order_id"]))
        if escalate:  # one open escalation per refund, however often it is checked
            db.execute(
                "INSERT INTO escalations (ticket_id, order_id, refund_id, reason, created_at)"
                " SELECT (SELECT ticket_id FROM approvals WHERE id = ?), ?, ?, ?, ?"
                " WHERE NOT EXISTS (SELECT 1 FROM escalations WHERE refund_id = ? AND status = 'open')",
                (refund["approval_id"], refund["order_id"], refund["id"], reason, now(), refund["id"]))
        # Written by code, so the ticket can't claim more than happened.
        db.execute("INSERT INTO messages (ticket_id, role, text, created_at)"
                   " SELECT ticket_id, 'notice', ?, ? FROM approvals WHERE id = ?",
                   (_RESULT[status].format(order=refund["order_id"], reason=reason), now(), refund["approval_id"]))


_RESULT = {
    "succeeded": "The refund for {order} succeeded with one payment.",
    "failed": "The refund for {order} failed and nothing was paid. {reason}",
    "unknown": "The refund for {order} is unknown, not failed: the payment company has not confirmed it. It was "
               'escalated, and a second refund is blocked until "Check again" settles it.',
}


def _save(db: Connection, refund: Row, **columns) -> None:
    """Column names come from the calls above, never from outside."""
    names = ", ".join(f"{name} = ?" for name in columns)
    db.execute(f"UPDATE refunds SET {names}, updated_at = ? WHERE id = ?", (*columns.values(), now(), refund["id"]))
    _log(db, "refund_step", columns, refund_id=refund["id"])


def _call(db: Connection, refund: Row, function: Callable[..., ProviderReply], *args) -> ProviderReply:
    """Every outside call goes through here, so each one is timed and in the audit log."""
    started = time.perf_counter()
    reply = function(db, refund["order_id"], *args)
    _log(db, "provider_call", {"call": function.__name__, **reply.model_dump()}, refund_id=refund["id"],
         duration_ms=round((time.perf_counter() - started) * 1000))
    return reply


def _wait(attempt: int) -> None:
    time.sleep(BACKOFF_SECONDS * (attempt - 1))  # no wait before the first


def _log(db: Connection, kind: str, data: dict, *, refund_id: int | None = None, ticket_id: int | None = None,
         duration_ms: int | None = None) -> None:
    db.execute("INSERT INTO events (kind, ticket_id, refund_id, data, duration_ms, created_at)"
               " VALUES (?, ?, ?, ?, ?, ?)", (kind, ticket_id, refund_id, json.dumps(data), duration_ms, now()))


def _row(db: Connection, refund_id: int) -> Row:
    row = db.execute("SELECT * FROM refunds WHERE id = ?", (refund_id,)).fetchone()
    if row is None:
        raise LookupError(f"There is no refund {refund_id}.")
    return row


def _refund(db: Connection, refund_id: int) -> Refund:
    row = _row(db, refund_id)
    return Refund(**{name: row[name] for name in Refund.model_fields})
