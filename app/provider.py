"""Pretend shipping and payment companies, plus chaos. Behaviour: docs/SPEC.md section 6.

Each function opens its own connection to the visitor's file and commits on it,
as an outside service would. It reads the chaos switch itself.
"""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from sqlite3 import Connection, Row

from app.db import connect, path_of, transaction
from app.models import ProviderReply

# Chaos touches these two orders only.
BUSY_ORDER = "ORD-5030"    # payment requests get a 503 at first
SILENT_ORDER = "ORD-5040"  # requests are carried out, but no reply ever arrives
BUSY_REPLIES = 2           # how many 503s a key gets before it is paid


def cancel_shipment(db: Connection, order_id: str) -> ProviderReply:
    """Safe to repeat. Refused once the parcel is delivered or lost."""
    with _company(db) as own:
        changed = own.execute(
            "UPDATE shipments SET status = 'cancelled'"
            " WHERE order_id = ? AND status IN ('processing', 'in_transit', 'cancelled')", (order_id,)).rowcount
    return ProviderReply(result="ok" if changed else "refused")


def reinstate_shipment(db: Connection, order_id: str) -> ProviderReply:
    """Safe to repeat: a shipment that is already back counts as done."""
    with _company(db) as own:
        # The status to restore is on the refund row, committed before the cancel, so it survives a
        # crash. An order has at most one refund that isn't failed, so this finds the right one.
        changed = own.execute(
            "UPDATE shipments SET status = r.shipment_was FROM refunds r"
            " WHERE shipments.order_id = ? AND r.order_id = shipments.order_id AND r.status <> 'failed'"
            " AND shipments.status IN ('cancelled', r.shipment_was)", (order_id,)).rowcount
    return ProviderReply(result="ok" if changed else "refused")


def pay(db: Connection, order_id: str, key: str, amount_paise: int) -> ProviderReply:
    """Pay once per key. Repeating a paid key returns the same payment. A voided key never pays."""
    with _company(db) as own:
        known = _payment(own, key)
        if known and known["status"] == "voided":
            return ProviderReply(result="refused", payment="voided")
        if known and (known["order_id"], known["amount_paise"]) != (order_id, amount_paise):
            return ProviderReply(result="refused")
        busy = (_chaos(own, order_id, BUSY_ORDER) and (known is None or (
            known["status"] == "unavailable" and known["requests"] < BUSY_REPLIES)))
        _record(own, order_id, key, amount_paise, "unavailable" if busy else "paid")
        if busy:
            return ProviderReply(result="unavailable")
        return _answer(own, order_id, "paid")


def payment_status(db: Connection, order_id: str, key: str) -> ProviderReply:
    with _company(db) as own:
        known = _payment(own, key)
        if known and known["order_id"] != order_id:
            return ProviderReply(result="refused")
        nothing_paid = known is None or known["status"] == "unavailable"
        return _answer(own, order_id, "not_found" if nothing_paid else known["status"])


def void_payment(db: Connection, order_id: str, key: str) -> ProviderReply:
    """payment='voided' means the key can never pay. payment='paid' means we were too late."""
    with _company(db) as own:
        known = _payment(own, key)
        if known and known["order_id"] != order_id:
            return ProviderReply(result="refused")
        if known and known["status"] == "paid":
            return _answer(own, order_id, "paid")
        # Recorded even for a key never seen before, so a delayed payment request finds it void.
        _record(own, order_id, key, known["amount_paise"] if known else 0, "voided")
        return _answer(own, order_id, "voided")


@contextmanager
def _company(db: Connection) -> Iterator[Connection]:
    """The outside company's own connection. Its work commits whatever happens to ours."""
    with closing(connect(path_of(db))) as own, transaction(own):
        yield own


def _payment(own: Connection, key: str) -> Row | None:
    return own.execute("SELECT * FROM provider_payments WHERE idempotency_key = ?", (key,)).fetchone()


def _record(own: Connection, order_id: str, key: str, amount_paise: int, status: str) -> None:
    own.execute(
        "INSERT INTO provider_payments (idempotency_key, order_id, amount_paise, status) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (idempotency_key) DO UPDATE SET status = excluded.status, requests = requests + 1",
        (key, order_id, amount_paise, status))


def _answer(own: Connection, order_id: str, payment: str) -> ProviderReply:
    """What we get back. The work is already done; under chaos only the reply is lost."""
    if _chaos(own, order_id, SILENT_ORDER):
        return ProviderReply(result="timeout")
    return ProviderReply(result="ok", payment=payment)


def _chaos(own: Connection, order_id: str, affected: str) -> bool:
    return order_id == affected and bool(own.execute("SELECT chaos FROM demo").fetchone()["chaos"])
