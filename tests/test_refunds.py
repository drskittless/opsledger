"""Approve, pay, fail, compensate and recover. Every test checks what is in the database afterwards."""

import sqlite3

import pytest

from app import provider, refunds, rules
from app.models import Approval, ApprovalClosed, Decision, ProviderReply

UNAVAILABLE = ProviderReply(result="unavailable")
TIMEOUT = ProviderReply(result="timeout")
real_pay = provider.pay


class Crash(BaseException):
    """Stands in for the process dying. Nothing in the app may catch it."""


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(refunds, "BACKOFF_SECONDS", 0)


@pytest.fixture
def ticket(db):
    return db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
                      " VALUES ('customer', 'Test', 'Refund', '')").lastrowid


@pytest.fixture
def propose(db, ticket):
    return lambda order_id: refunds.propose(db, ticket, order_id)


@pytest.fixture
def approve(db, propose):
    return lambda order_id: refunds.approve(db, propose(order_id).id)


@pytest.fixture
def fake(monkeypatch):
    """fake("pay", reply) makes a provider function give that reply (or raise it) and counts the calls."""
    def replace(name, reply):
        calls = []

        def answer(db, *args):
            calls.append(args)
            if isinstance(reply, type):
                raise reply
            return reply
        monkeypatch.setattr(provider, name, answer)
        return calls
    return replace


def chaos(db, on):
    db.execute("UPDATE demo SET chaos = ?", (on,))


def payments(db, order_id):
    return [row[0] for row in db.execute(
        "SELECT amount_paise FROM provider_payments WHERE order_id = ? AND status = 'paid'", (order_id,))]


def shipment(db, order_id):
    return db.execute("SELECT status FROM shipments WHERE order_id = ?", (order_id,)).fetchone()[0]


def order(db, order_id):
    return db.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()[0]


def escalations(db, refund):
    return [row[0] for row in db.execute(
        "SELECT status FROM escalations WHERE refund_id = ? ORDER BY id", (refund.id,))]


def refund_count(db, order_id):
    return db.execute("SELECT count(*) FROM refunds WHERE order_id = ?", (order_id,)).fetchone()[0]


# --- Approvals --------------------------------------------------------------

def test_a_proposal_changes_nothing_until_it_is_approved(db, propose):
    approval = propose("ORD-1002")
    assert (approval.status, approval.decision.amount_paise) == ("open", 680000)
    assert (refund_count(db, "ORD-1002"), payments(db, "ORD-1002")) == (0, [])


def test_approving_pays_the_approved_amount(db, approve):
    refund = approve("ORD-1002")
    assert (refund.status, refund.step, refund.amount_paise, refund.attempts) == ("succeeded", "done", 680000, 1)
    assert (payments(db, "ORD-1002"), order(db, "ORD-1002")) == ([680000], "refunded")


def test_an_undelivered_order_is_cancelled_and_refunded(db, approve):
    assert approve("ORD-5040").status == "succeeded"
    assert (shipment(db, "ORD-5040"), order(db, "ORD-5040")) == ("cancelled", "cancelled")


def test_approving_twice_pays_once(db, propose):
    approval = propose("ORD-1001")
    assert refunds.approve(db, approval.id) == refunds.approve(db, approval.id)
    assert payments(db, "ORD-1001") == [499900]


def test_a_new_proposal_replaces_the_open_one(db, propose):
    old, new = propose("ORD-1003"), propose("ORD-1002")
    with pytest.raises(ApprovalClosed, match="newer request"):
        refunds.approve(db, old.id)
    assert refunds.approve(db, new.id).order_id == "ORD-1002"
    assert payments(db, "ORD-1003") == []


def test_a_denied_order_leaves_no_approval_open(db, propose):
    propose("ORD-1001")
    assert isinstance(propose("ORD-1008"), Decision)
    assert refunds.void_open(db, "nothing to close") is None


def test_an_unknown_order_is_an_error_and_keeps_the_open_approval(db, propose):
    approval = propose("ORD-1001")
    with pytest.raises(LookupError, match="ORD-9999"):
        propose("ORD-9999")
    assert refunds.approve(db, approval.id).status == "succeeded"


def test_an_expired_approval_is_voided(db, propose):
    approval = propose("ORD-1001")
    db.execute("UPDATE approvals SET expires_at = '2000-01-01T00:00:00+00:00'")
    with pytest.raises(ApprovalClosed, match="expired"):
        refunds.approve(db, approval.id)
    assert db.execute("SELECT status FROM approvals").fetchone()[0] == "voided"
    assert refund_count(db, "ORD-1001") == 0


@pytest.mark.parametrize("change", [
    "UPDATE orders SET on_hold = 1 WHERE id = 'ORD-1001'",
    "UPDATE orders SET total_paise = 1 WHERE id = 'ORD-1001'",
    "UPDATE approvals SET amount_paise = 1",
])
def test_any_change_after_the_proposal_voids_it(db, propose, change):
    approval = propose("ORD-1001")
    db.execute(change)
    for _ in range(2):  # the void was saved, so a second click can't get through either
        with pytest.raises(ApprovalClosed, match="changed"):
            refunds.approve(db, approval.id)
    assert (refund_count(db, "ORD-1001"), payments(db, "ORD-1001")) == (0, [])


def test_new_rules_void_an_open_approval(db, propose, monkeypatch):
    approval = propose("ORD-1001")
    monkeypatch.setattr(rules, "VERSION", "next")
    with pytest.raises(ApprovalClosed, match="policy rules changed"):
        refunds.approve(db, approval.id)


def test_a_rejected_approval_cannot_be_used(db, propose):
    approval = propose("ORD-1001")
    assert refunds.reject(db, approval.id).status == "rejected"
    assert refunds.reject(db, approval.id).status == "rejected"
    with pytest.raises(ApprovalClosed, match="rejected"):
        refunds.approve(db, approval.id)
    assert payments(db, "ORD-1001") == []


def test_a_used_approval_cannot_be_rejected(db, propose):
    approval = propose("ORD-1001")
    refunds.approve(db, approval.id)
    with pytest.raises(ApprovalClosed, match="already used"):
        refunds.reject(db, approval.id)


# --- Chaos ------------------------------------------------------------------

def test_a_503_is_retried_with_one_payment(db, approve):
    chaos(db, True)
    refund = approve("ORD-5030")
    assert (refund.status, refund.attempts) == ("succeeded", 3)
    assert payments(db, "ORD-5030") == [refund.amount_paise]


def test_a_timeout_stays_unknown_until_the_payment_company_answers(db, approve, propose):
    chaos(db, True)
    refund = approve("ORD-5040")
    assert (refund.status, refund.attempts, shipment(db, "ORD-5040")) == ("unknown", 1, "cancelled")
    assert isinstance(propose("ORD-5040"), Decision)  # the order stays locked

    assert refunds.check_again(db, refund.id).status == "unknown"
    assert escalations(db, refund) == ["open"]  # not one per check

    chaos(db, False)
    settled = refunds.check_again(db, refund.id)
    assert (settled.status, settled.attempts, settled.reason) == ("succeeded", 1, None)
    assert refunds.check_again(db, refund.id) == settled
    assert (payments(db, "ORD-5040"), escalations(db, refund)) == ([349900], ["resolved"])
    assert (shipment(db, "ORD-5040"), order(db, "ORD-5040")) == ("cancelled", "cancelled")


def test_chaos_leaves_other_orders_alone(db, approve):
    chaos(db, True)
    assert approve("ORD-1001").attempts == 1


# --- Failure and compensation -----------------------------------------------

def test_no_payment_is_sent_if_the_shipment_cannot_be_cancelled(db, approve, fake):
    fake("cancel_shipment", ProviderReply(result="refused"))
    sent = fake("pay", UNAVAILABLE)
    refund = approve("ORD-5040")
    assert (refund.status, sent, escalations(db, refund)) == ("failed", [], ["open"])


def test_when_attempts_run_out_the_key_is_voided_and_the_shipment_comes_back(db, approve, propose, fake):
    sent = fake("pay", UNAVAILABLE)
    refund = approve("ORD-5040")
    assert (refund.status, refund.attempts, len(sent), len(set(sent))) == ("failed", 3, 3, 1)
    assert (shipment(db, "ORD-5040"), order(db, "ORD-5040")) == ("in_transit", "open")
    assert "reinstated" in refund.reason

    # The original request turns up late. The key is void, so it can't pay.
    assert real_pay(db, *sent[0]).payment == "voided"
    assert payments(db, "ORD-5040") == []
    assert isinstance(propose("ORD-5040"), Approval)  # a failed refund frees the order


def test_a_timeout_that_never_arrived_is_resent_with_the_same_key(db, approve, fake):
    sent = fake("pay", TIMEOUT)
    refund = approve("ORD-1001")
    assert (refund.status, len(sent), len(set(sent))) == ("failed", 3, 1)


def test_void_answered_paid_means_the_refund_succeeded(db, approve, fake):
    fake("pay", UNAVAILABLE)
    fake("void_payment", ProviderReply(result="ok", payment="paid"))
    assert approve("ORD-5040").status == "succeeded"
    assert shipment(db, "ORD-5040") == "cancelled"


def test_an_unanswered_void_never_reinstates(db, approve, fake, monkeypatch):
    fake("pay", UNAVAILABLE)
    with monkeypatch.context() as during:
        during.setattr(provider, "void_payment", lambda *args: TIMEOUT)
        refund = approve("ORD-5040")
    assert (refund.status, shipment(db, "ORD-5040"), escalations(db, refund)) == ("unknown", "cancelled", ["open"])

    # The company answers again: not paid, no attempts left, so void and reinstate.
    assert refunds.check_again(db, refund.id).status == "failed"
    assert (shipment(db, "ORD-5040"), escalations(db, refund)) == ("in_transit", ["resolved"])


def test_a_failed_reinstate_is_reported_and_escalated(db, approve, fake):
    fake("pay", UNAVAILABLE)
    fake("reinstate_shipment", TIMEOUT)
    refund = approve("ORD-5040")
    assert (refund.status, escalations(db, refund)) == ("failed", ["open"])
    assert "could not be reinstated" in refund.reason


# --- Crashes ----------------------------------------------------------------

@pytest.mark.parametrize("call", ["cancel_shipment", "pay"])
@pytest.mark.parametrize("arrived", [True, False])
def test_a_crash_during_a_call_is_finished_with_one_payment(db, approve, monkeypatch, call, arrived):
    real = getattr(provider, call)

    def die(*args):
        if arrived:
            real(*args)
        raise Crash

    with monkeypatch.context() as during, pytest.raises(Crash):
        during.setattr(provider, call, die)
        approve("ORD-5040")

    [refund] = refunds.recover(db)
    assert (refund.status, payments(db, "ORD-5040")) == ("succeeded", [349900])
    assert refund.attempts == (2 if call == "pay" and not arrived else 1)  # never resent if it was paid
    assert refunds.recover(db) == []


@pytest.mark.parametrize("call", ["void_payment", "reinstate_shipment"])
def test_a_crash_while_undoing_is_finished(db, approve, fake, monkeypatch, call):
    fake("pay", UNAVAILABLE)
    real = getattr(provider, call)

    def die(*args):
        real(*args)
        raise Crash

    with monkeypatch.context() as during, pytest.raises(Crash):
        during.setattr(provider, call, die)
        approve("ORD-5040")
    [refund] = refunds.recover(db)
    assert (refund.status, shipment(db, "ORD-5040"), payments(db, "ORD-5040")) == ("failed", "in_transit", [])


def test_recovery_leaves_an_unknown_refund_for_check_again(db, approve):
    chaos(db, True)
    approve("ORD-5040")
    chaos(db, False)
    assert refunds.recover(db) == []


# --- The payment company and the database -----------------------------------

def test_a_key_pays_once_and_only_for_its_own_order_and_amount(db):
    for _ in range(2):
        assert provider.pay(db, "ORD-1001", "key", 100).payment == "paid"
    assert provider.pay(db, "ORD-1001", "key", 200).result == "refused"
    assert provider.pay(db, "ORD-1002", "key", 100).result == "refused"
    assert (payments(db, "ORD-1001"), payments(db, "ORD-1002")) == ([100], [])


def test_a_key_voided_before_it_was_ever_seen_never_pays(db):
    assert provider.void_payment(db, "ORD-1001", "key").payment == "voided"
    assert provider.pay(db, "ORD-1001", "key", 100).payment == "voided"
    assert payments(db, "ORD-1001") == []


def test_the_database_refuses_a_second_live_refund(db, approve):
    refund = approve("ORD-1001")
    with pytest.raises(sqlite3.IntegrityError, match="refunds.order_id"):
        db.execute("INSERT INTO refunds (order_id, idempotency_key, action, amount_paise, status, step, created_at,"
                   " updated_at) VALUES (?, 'other', 'refund', 1, 'pending', 'created', '', '')", (refund.order_id,))


def test_every_payment_request_is_in_the_audit_log_without_its_key(db, approve):
    chaos(db, True)
    refund = approve("ORD-5030")
    rows = db.execute("SELECT data, duration_ms FROM events WHERE kind = 'provider_call' AND refund_id = ?",
                      (refund.id,)).fetchall()
    assert len(rows) == 3
    assert all(row["duration_ms"] is not None and "approval-" not in row["data"] for row in rows)
