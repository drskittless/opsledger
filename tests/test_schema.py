"""The database itself refuses a second refund, whatever the code above it does."""

import sqlite3

import pytest

from app.db import order_facts, transaction
from app.models import OrderArgs, OrderFacts

ADD_REFUND = """INSERT INTO refunds (order_id, idempotency_key, action, amount_paise, status, step, created_at, updated_at)
                VALUES ('ORD-1001', ?, 'refund', 499900, ?, 'pay_sent', '', '')"""


@pytest.mark.parametrize("live", ["pending", "unknown", "succeeded"])
def test_one_live_refund_per_order(db, live):
    db.execute(ADD_REFUND, ("first", live))
    with pytest.raises(sqlite3.IntegrityError, match="refunds.order_id"):
        db.execute(ADD_REFUND, ("second", "pending"))


def test_a_failed_refund_frees_the_order_but_its_key_is_never_reused(db):
    db.execute(ADD_REFUND, ("first", "failed"))
    with pytest.raises(sqlite3.IntegrityError, match="idempotency_key"):
        db.execute(ADD_REFUND, ("first", "pending"))
    db.execute(ADD_REFUND, ("second", "pending"))


def test_a_failed_transaction_leaves_nothing_behind(db):
    with pytest.raises(RuntimeError):
        with transaction(db):
            db.execute(ADD_REFUND, ("first", "pending"))
            raise RuntimeError("crash")
    assert db.execute("SELECT count(*) FROM refunds WHERE order_id = 'ORD-1001'").fetchone()[0] == 0


def test_order_facts(db):
    facts = order_facts(db, "ORD-1002")
    assert (facts.total_paise, facts.live_refund, facts.defect_verified) == (800000, None, False)
    assert order_facts(db, "ORD-9999") is None


def test_the_rules_engine_never_receives_free_text():
    assert not {field for field in OrderFacts.model_fields if "note" in field}


@pytest.mark.parametrize("arguments", [
    '{"order_id": "1002"}',
    '{"order_id": "ORD-1002\\n"}',
    '{"order_id": 1002}',
    '{"order_id": "ORD-1002", "amount": 800000}',
    '{}',
])
def test_order_tools_reject_loose_or_extra_arguments(arguments):
    with pytest.raises(ValueError):
        OrderArgs.model_validate_json(arguments)
