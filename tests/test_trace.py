"""The trace of a reply, through the real routes, with scripted replies and no keys."""

import json
from decimal import Decimal
from uuid import uuid4

import pytest

from app import llm, main, refunds, sandbox, trace


@pytest.fixture
def new_visitor(browser, monkeypatch):
    monkeypatch.setattr(main, "_recent", main.defaultdict(main.deque))
    monkeypatch.setattr(refunds, "BACKOFF_SECONDS", 0)

    def new():
        visitor = browser()
        visitor.get("/api/state")
        return visitor
    return new


@pytest.fixture
def visitor(new_visitor):
    return new_visitor()


def ask(visitor, preset) -> dict:
    """Open a preset's ticket and send its message, as the page does."""
    ticket = visitor.post("/api/tickets", json={"preset": preset}).json()
    return visitor.post("/api/chat", json={"ticket_id": ticket["id"], "text": ticket["subject"]}).json()


def trace_of(visitor, turn_id) -> dict:
    reply = visitor.get(f"/api/trace/{turn_id}")
    assert reply.status_code == 200
    return reply.json()


def database(visitor):
    return sandbox.connect(visitor.cookies[main.COOKIE])


def test_a_scripted_reply_shows_its_scores_tool_json_and_times(visitor):
    reply = ask(visitor, "conflict")
    found = trace_of(visitor, reply["turn_id"])
    steps = found["steps"]
    assert [s["kind"] for s in steps] == ["llm_call", "tool_call", "search", "tool_call",
                                          "llm_call", "tool_call", "llm_call"]
    assert [s["duration_ms"] for s in steps if s["kind"] == "llm_call"] == [0, 0, 0]
    assert all(s["duration_ms"] is not None for s in steps)
    results = next(s for s in steps if s["kind"] == "search")["data"]["results"]
    assert results and all(r["citation"] and r["score"] > 0 for r in results)
    tool = next(s for s in steps if s["label"] == "Tool: lookup_order")
    assert json.loads(tool["data"]["arguments"]) == {"order_id": "ORD-1003"}
    assert tool["data"]["result"]["record"]["order_id"] == "ORD-1003"
    totals = found["totals"]
    assert (totals["replies"], totals["model_calls"], Decimal(totals["usd"])) == (1, 3, 0)
    assert (totals["timed_replies"], totals["p50_ms"], totals["p95_ms"]) == (0, None, None)


def test_payment_retries_appear_after_approval_and_no_key_does(visitor):
    reply = ask(visitor, "conflict")
    db = database(visitor)
    approval = refunds.propose(db, reply["ticket_id"], "ORD-5030")
    visitor.post("/api/chaos", json={"on": True})
    assert visitor.post(f"/api/approvals/{approval.id}/approve", json={}).json()["status"] == "succeeded"
    keys = [row[0] for row in db.execute("SELECT idempotency_key FROM refunds")]
    db.close()

    response = visitor.get(f"/api/trace/{reply['turn_id']}")
    steps = response.json()["refunds"]
    payments = [(s["label"], s["retry"]) for s in steps
                if s["kind"] == "provider_call" and s["data"]["call"] == "pay"]
    assert payments == [("ORD-5030 pay: 503 unavailable", False), ("ORD-5030 pay: 503 unavailable", True),
                        ("ORD-5030 pay: ok", True)]
    assert all(s["duration_ms"] is not None for s in steps if s["kind"] == "provider_call")
    assert "idempotency" not in response.text
    assert keys and not any(f'"{key}"' in response.text for key in keys)


def add_call(db, turn_id, data, duration_ms=None):
    db.execute("INSERT INTO events (kind, turn_id, ticket_id, data, duration_ms, created_at)"
               " VALUES ('llm_call', ?, 1, ?, ?, '2026-12-31T00:00:00+00:00')",
               (turn_id, json.dumps(data), duration_ms))


def used(provider, tokens_in, tokens_out):
    return {"provider": provider, "model": llm.LIVE[provider][1], "input_tokens": tokens_in,
            "output_tokens": tokens_out}


def test_totals_and_cost_worked_out_by_hand(db):
    db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
               " VALUES ('staff', 'Test', 'Test', '2026-12-31T00:00:00+00:00')")
    first, second = uuid4().hex, uuid4().hex
    add_call(db, first, used("gemini", 1000, 100), 400)
    add_call(db, first, used("gemini", 2000, 200), 600)
    add_call(db, second, {"provider": "gemini", "error": 'gemini: HTTP 429 {"org": "secret-org"}', "quota": True})
    add_call(db, second, used("groq", 3000, 300), 2500)

    found = trace.of_turn(db, second)
    totals = found.totals
    assert (totals.replies, totals.model_calls, totals.input_tokens, totals.output_tokens) == (2, 4, 6000, 600)
    # Gemini: 3000 x 0.30 + 300 x 2.50 = 1650. Groq: 3000 x 0.33 + 300 x 0.71 = 1203. Per million tokens.
    assert totals.usd == Decimal("0.002853")
    assert (totals.timed_replies, totals.p50_ms, totals.p95_ms) == (2, 1000, 2500)
    assert [s.retry for s in found.steps] == [False, True]  # the second model was a second try
    assert found.steps[0].data["error"] == "gemini: HTTP 429"

    add_call(db, second, used("groq", 1, 1) | {"model": "a-model-with-no-price"}, 1)
    assert trace.of_turn(db, second).totals.usd is None


def test_a_rejected_reply_marks_the_next_call_as_a_retry(db):
    db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
               " VALUES ('staff', 'Test', 'Test', '2026-12-31T00:00:00+00:00')")
    turn = uuid4().hex
    add_call(db, turn, used("gemini", 1, 1), 5)
    db.execute("INSERT INTO events (kind, turn_id, ticket_id, data, created_at) VALUES ('citation_check', ?, 1,"
               " '{\"problems\": [\"no citation\"], \"text\": \"x\"}', '2026-12-31T00:00:00+00:00')", (turn,))
    add_call(db, turn, used("gemini", 1, 1), 5)
    steps = trace.of_turn(db, turn).steps
    assert [(s.label.split(":")[0], s.retry) for s in steps] == [
        ("Model call", False), ("Citation check failed", False), ("Model call", True)]


@pytest.mark.parametrize("values, percent, expected", [
    ([], 95, None),
    ([7], 50, 7),
    ([7], 95, 7),
    ([30, 10, 20], 50, 20),
    (list(range(1, 21)), 50, 10),
    (list(range(1, 21)), 95, 19),
    (list(range(1, 101)), 95, 95),
])
def test_percentile_is_nearest_rank(values, percent, expected):
    assert trace.percentile(values, percent) == expected


def test_only_the_visitor_who_asked_can_read_a_trace(new_visitor):
    mine, theirs = new_visitor(), new_visitor()
    turn_id = ask(mine, "injection")["turn_id"]
    assert theirs.get(f"/api/trace/{turn_id}").status_code == 404
    for wrong in (uuid4().hex, "not-a-turn", "1 OR 1=1", turn_id.upper()):
        assert mine.get(f"/api/trace/{wrong}").status_code == 404
