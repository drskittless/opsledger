"""Pretend shipping and payment companies, plus chaos. Behaviour: docs/SPEC.md section 6.

Each function opens its own connection to the visitor's file and commits on it,
as an outside service would. It reads the chaos switch itself.
"""

from sqlite3 import Connection

from app.models import ProviderReply


def cancel_shipment(db: Connection, order_id: str) -> ProviderReply:
    raise NotImplementedError("PLAN task 2.5")


def reinstate_shipment(db: Connection, order_id: str) -> ProviderReply:
    raise NotImplementedError("PLAN task 2.5")


def pay(db: Connection, order_id: str, key: str, amount_paise: int) -> ProviderReply:
    """Pay once per key. Repeating a paid key returns the same payment. A voided key never pays."""
    raise NotImplementedError("PLAN task 2.5")


def payment_status(db: Connection, order_id: str, key: str) -> ProviderReply:
    raise NotImplementedError("PLAN task 2.5")


def void_payment(db: Connection, order_id: str, key: str) -> ProviderReply:
    """payment='voided' means the key can never pay. payment='paid' means we were too late."""
    raise NotImplementedError("PLAN task 2.5")
