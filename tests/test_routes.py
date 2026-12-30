"""Tickets, chat, approvals and checks through the real routes. Only the model is missing."""

import pytest

from app import agent, llm, main, refunds, sandbox
from app.models import TurnResult


@pytest.fixture
def visitor(browser, monkeypatch):
    """A browser with a fresh copy. Chat only proposes the order named in the message."""
    def run_turn(db, ticket_id, text, only=None):
        proposed = refunds.propose(db, ticket_id, text)
        return TurnResult(turn_id="t", ticket_id=ticket_id, text="ok", approval=proposed, provider="scripted")

    monkeypatch.setattr(agent, "run_turn", run_turn)
    monkeypatch.setattr(main, "_recent", main.defaultdict(main.deque))
    visitor = browser()
    visitor.get("/api/state")
    return visitor


def propose(visitor, order_id) -> int:
    ticket = visitor.post("/api/tickets", json={}).json()
    chat = visitor.post("/api/chat", json={"ticket_id": ticket["id"], "text": order_id})
    return chat.json()["approval"]["id"]


def refunds_of(visitor, order_id) -> list[dict]:
    return [r for r in visitor.get("/api/state").json()["refunds"] if r["order_id"] == order_id]


def notices(visitor) -> list[str]:
    return [m["text"] for m in visitor.get("/api/state").json()["ticket"]["messages"] if m["role"] == "notice"]


def test_approving_twice_makes_one_refund_and_says_so_once(visitor):
    approval = propose(visitor, "ORD-1002")
    first = visitor.post(f"/api/approvals/{approval}/approve", json={})
    second = visitor.post(f"/api/approvals/{approval}/approve", json={})
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert [(r["status"], r["amount_paise"]) for r in refunds_of(visitor, "ORD-1002")] == [("succeeded", 680000)]
    assert len(notices(visitor)) == 1


def test_a_rejected_approval_cannot_be_used(visitor):
    approval = propose(visitor, "ORD-1002")
    for _ in range(2):
        assert visitor.post(f"/api/approvals/{approval}/reject", json={}).json()["status"] == "rejected"
    assert len(notices(visitor)) == 1
    assert visitor.post(f"/api/approvals/{approval}/approve", json={}).status_code == 409
    assert refunds_of(visitor, "ORD-1002") == []


def test_a_new_ticket_voids_the_open_approval(visitor):
    approval = propose(visitor, "ORD-1002")
    visitor.post("/api/tickets", json={})
    assert visitor.get("/api/state").json()["approval"] is None
    assert visitor.post(f"/api/approvals/{approval}/approve", json={}).status_code == 409


def test_unknown_refund_is_settled_by_check_again(visitor, monkeypatch):
    monkeypatch.setattr(refunds.time, "sleep", lambda _: None)
    visitor.post("/api/chaos", json={"on": True})
    refund = visitor.post(f"/api/approvals/{propose(visitor, 'ORD-5040')}/approve", json={}).json()
    assert refund["status"] == "unknown"
    assert visitor.get("/api/state").json()["escalations"][0]["refund_id"] == refund["id"]
    visitor.post("/api/chaos", json={"on": False})
    assert visitor.post(f"/api/refunds/{refund['id']}/check", json={}).json()["status"] == "succeeded"
    assert visitor.get("/api/state").json()["escalations"] == []
    assert "unknown" in notices(visitor)[0] and "succeeded" in notices(visitor)[1]


def test_opening_the_page_finishes_a_refund_cut_short(visitor):
    approval = propose(visitor, "ORD-1001")
    visitor.post(f"/api/approvals/{approval}/approve", json={})
    db = sandbox.connect(visitor.cookies[main.COOKIE])
    db.execute("UPDATE refunds SET status = 'pending', step = 'pay_sent' WHERE order_id = 'ORD-1001'")
    db.close()
    assert [r["status"] for r in refunds_of(visitor, "ORD-1001")] == ["succeeded"]


def test_a_crash_right_after_the_result_does_not_lose_the_message(visitor):
    """The result and its message are saved together, so the refund can't end without the ticket saying so."""
    approval = propose(visitor, "ORD-1001")
    db = sandbox.connect(visitor.cookies[main.COOKIE])
    refunds.approve(db, approval)  # the route never got to run any code after this
    db.close()
    assert notices(visitor) == ["The refund for ORD-1001 succeeded with one payment."]


def test_the_chaos_preset_opens_a_ticket_and_switches_chaos_on(visitor):
    ticket = visitor.post("/api/tickets", json={"preset": "chaos"}).json()
    assert ticket["subject"] == llm.PRESETS["chaos"].text
    assert ticket["raised_by"] == llm.PRESETS["chaos"].raised_by
    assert visitor.get("/api/state").json()["chaos"] is True


@pytest.mark.parametrize("path, body", [
    ("/api/chat", {"ticket_id": 99, "text": "hi"}),
    ("/api/approvals/99/approve", {}),
    ("/api/approvals/99/reject", {}),
    ("/api/refunds/99999/check", {}),
])
def test_missing_records_are_404(visitor, path, body):
    assert visitor.post(path, json=body).status_code == 404


def test_one_message_at_a_time(visitor):
    ticket = visitor.post("/api/tickets", json={}).json()["id"]
    session = visitor.cookies[main.COOKIE]
    main._chatting.add(session)
    try:
        assert visitor.post("/api/chat", json={"ticket_id": ticket, "text": "ORD-1001"}).status_code == 409
        assert visitor.post("/api/tickets", json={}).status_code == 409
    finally:
        main._chatting.discard(session)


def test_chat_is_rate_limited(visitor, monkeypatch):
    monkeypatch.setattr(main, "SESSION_LIMIT", (2, 60))
    ticket = visitor.post("/api/tickets", json={}).json()["id"]
    statuses = [visitor.post("/api/chat", json={"ticket_id": ticket, "text": "ORD-1001"}).status_code
                for _ in range(3)]
    assert statuses == [200, 200, 429]
