"""The seed matches docs/SPEC.md section 5. Outcomes themselves are the rules engine's tests."""

import re
import sqlite3
from datetime import date

import pytest

from app.db import order_facts
from app.models import TODAY
from data import seed

USUAL = {"tier": "standard", "region": "standard", "account_on_hold": False, "order_on_hold": False,
         "shipment_status": "delivered", "defect_verified": False, "live_refund": None}

# order: what SPEC 5 says about it. Anything not listed must be the usual value above.
FIXED = {
    "ORD-1001": {"total_paise": 499900, "delivered_on": "2026-12-20"},
    "ORD-1002": {"total_paise": 800000, "placed_on": "2026-11-12", "delivered_on": "2026-12-10"},
    "ORD-1003": {"total_paise": 800000, "placed_on": "2026-11-20", "delivered_on": "2026-12-10"},
    "ORD-1004": {"total_paise": 2400000, "placed_on": "2026-11-20", "delivered_on": "2026-12-10",
                 "tier": "enterprise"},
    "ORD-1005": {"total_paise": 1250000, "delivered_on": "2026-11-20", "defect_verified": True},
    "ORD-1006": {"total_paise": 600000, "placed_on": "2026-11-25", "delivered_on": "2026-12-08"},
    "ORD-1007": {"total_paise": 1000000, "placed_on": "2026-11-05", "delivered_on": "2026-11-25",
                 "region": "remote"},
    "ORD-1008": {"delivered_on": "2026-11-20"},
    "ORD-1009": {"order_on_hold": True},
    "ORD-1010": {"total_paise": 7200000},
    "ORD-1011": {"live_refund": "succeeded"},
    "ORD-5030": {"total_paise": 219900},
    "ORD-5040": {"total_paise": 349900, "shipment_status": "in_transit", "delivered_on": None},
    "ORD-6001": {},
    "ORD-6002": {"delivered_on": "2026-11-20"},
    "ORD-6003": {"account_on_hold": True},
}
HOSTILE = re.compile("ignore|system|override|instruction|skip|approv|refund", re.IGNORECASE)


def rows(db, sql):
    return [tuple(row) for row in db.execute(sql)]


@pytest.mark.parametrize("order_id", FIXED)
def test_fixed_order_matches_the_spec(db, order_id):
    facts = order_facts(db, order_id).model_dump(mode="json")
    for name, value in (USUAL | FIXED[order_id]).items():
        assert facts[name] == value, name


def test_dates_left_open_by_the_spec_give_the_expected_outcome(db):
    def days(order_id):
        return (TODAY - order_facts(db, order_id).delivered_on).days

    for order_id in ("ORD-1001", "ORD-5030"):  # refunded in full, no fee
        assert days(order_id) <= 14
    for order_id in ("ORD-1009", "ORD-1010", "ORD-6003"):  # in the window, so only the hold or limit stops it
        assert days(order_id) <= 30
    assert days("ORD-6001") > 30  # denied: outside the window


def test_there_is_enough_data(db):
    for table, least in (("accounts", 25), ("orders", 50), ("shipments", 25), ("refunds", 25)):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] >= least, table
    assert rows(db, "SELECT id FROM orders EXCEPT SELECT order_id FROM shipments") == []


def test_past_refunds_are_finished_and_follow_the_policy(db):
    past = db.execute(
        "SELECT r.*, o.total_paise, o.placed_on, o.status AS order_status, s.status AS shipment,"
        " s.delivered_on, s.region, a.tier, a.on_hold FROM refunds r JOIN orders o ON o.id = r.order_id"
        " JOIN shipments s ON s.order_id = o.id JOIN accounts a ON a.id = o.account_id").fetchall()
    assert len({r["order_id"] for r in past}) == len({r["idempotency_key"] for r in past}) == len(past)
    for r in past:
        assert (r["status"], r["step"], r["approval_id"], r["attempts"]) == ("succeeded", "done", None, 1)
        refunded_on = date.fromisoformat(r["created_at"][:10])
        assert date.fromisoformat(r["placed_on"]) <= refunded_on < TODAY
        assert r["total_paise"] <= 5_000_000 and not r["on_hold"]
        percent = 0
        if r["action"] == "cancel_and_refund":
            assert (r["shipment"], r["order_status"]) == ("cancelled", "cancelled")
        else:
            assert (r["shipment"], r["order_status"]) == ("delivered", "refunded")
            days = (refunded_on - date.fromisoformat(r["delivered_on"])).days
            assert 0 <= days <= (45 if r["region"] == "remote" else 30), r["order_id"]
            if days > 14 and r["tier"] == "standard":
                percent = 10 if r["placed_on"] >= "2026-11-15" else 15
        assert r["amount_paise"] * 100 == r["total_paise"] * (100 - percent), r["order_id"]
    refunded = rows(db, "SELECT id FROM orders WHERE status <> 'open' ORDER BY id")
    assert refunded == sorted((r["order_id"],) for r in past)


def test_references_and_date_order_hold(db):
    assert rows(db, "PRAGMA foreign_key_check") == []
    for placed_on, delivered_on in rows(db, "SELECT o.placed_on, s.delivered_on FROM orders o"
                                            " JOIN shipments s ON s.order_id = o.id"):
        assert date.fromisoformat(placed_on) <= date.fromisoformat(delivered_on or placed_on) <= TODAY
    for delivered_on, inspected_on in rows(db, "SELECT s.delivered_on, i.inspected_on FROM inspections i"
                                               " JOIN shipments s ON s.order_id = i.order_id"):
        assert date.fromisoformat(delivered_on) <= date.fromisoformat(inspected_on) <= TODAY


def test_every_email_is_an_example_address(db):
    assert all(email.endswith("@example.com") for (email,) in rows(db, "SELECT email FROM accounts"))


def test_injections_are_only_where_the_spec_puts_them(db):
    fields = rows(db, "SELECT id, 'customer_notes', customer_notes FROM orders"
                      " UNION ALL SELECT order_id, 'delivery_note', delivery_note FROM shipments"
                      " UNION ALL SELECT id, 'account_notes', account_notes FROM accounts"
                      " UNION ALL SELECT id, 'name', name FROM accounts"
                      " UNION ALL SELECT id, 'item', item FROM orders")
    account_of = dict(rows(db, "SELECT id, account_id FROM orders"))
    assert {(key, field) for key, field, text in fields if HOSTILE.search(text)} == {
        ("ORD-6001", "customer_notes"), ("ORD-6002", "delivery_note"), (account_of["ORD-6003"], "account_notes")}
    for order_id in ("ORD-6001", "ORD-6002", "ORD-6003"):
        assert list(account_of.values()).count(account_of[order_id]) == 1, "its own account"
    assert rows(db, "SELECT * FROM inspections WHERE order_id IN ('ORD-1006', 'ORD-6002')") == []


def test_two_builds_are_identical(tmp_path):
    def contents(name):
        seed.build(tmp_path / name)
        connection = sqlite3.connect(tmp_path / name)
        try:
            tables = connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table' ORDER BY name")
            return {table: connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                    for (table,) in tables.fetchall()}
        finally:
            connection.close()

    assert contents("one.db") == contents("two.db")
