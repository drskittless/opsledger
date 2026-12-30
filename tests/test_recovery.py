"""Try to break the refund engine: crash it everywhere, lose replies, deliver payments late, click all at once.

The first part is a small search. It stops the app at every database write and every provider call, then
does the same to each recovery, and goes on until no new situation turns up.
"""

import functools
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

from app import agent, main, provider, refunds, sandbox
from app.models import Approval, ProviderReply, TurnResult

CALLS = ("cancel_shipment", "pay", "payment_status", "void_payment", "reinstate_shipment")
real = {name: getattr(provider, name) for name in CALLS}


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(refunds, "BACKOFF_SECONDS", 0)


def one(db, sql, *args):
    row = db.execute(sql, args).fetchone()
    return row and tuple(row)


def propose(db, order_id) -> Approval:
    ticket = db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
                        " VALUES ('customer', 'Test', 'Refund', '')").lastrowid
    return refunds.propose(db, ticket, order_id)


def check(db, order_id, shipment_was, amount) -> list[str]:
    """What must hold at every moment, even halfway through a crash. Returns each refund's status."""
    paid = [tuple(row) for row in db.execute(
        "SELECT idempotency_key, amount_paise FROM provider_payments WHERE order_id = ? AND status = 'paid'",
        (order_id,))]
    assert len(paid) <= 1, "paid twice"
    order, shipment = one(db, "SELECT o.status, s.status FROM orders o JOIN shipments s ON s.order_id = o.id"
                              " WHERE o.id = ?", order_id)
    found = db.execute("SELECT * FROM refunds WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()
    for refund in found:
        status, key = refund["status"], refund["idempotency_key"]
        cancels = refund["action"] == "cancel_and_refund"
        voided = one(db, "SELECT 1 FROM provider_payments WHERE idempotency_key = ? AND status = 'voided'", key)
        cannot_pay = voided or refund["attempts"] == 0
        escalated, = one(db, "SELECT count(*) FROM escalations WHERE refund_id = ? AND status = 'open'", refund["id"])
        assert refund["amount_paise"] == amount and refund["attempts"] <= refunds.MAX_ATTEMPTS and escalated <= 1
        if status == "succeeded":
            assert paid == [(key, amount)] and not escalated
            assert (order, shipment) == (("cancelled", "cancelled") if cancels else ("refunded", shipment_was))
        elif status == "failed":
            assert cannot_pay, "called failed, but it could still be paid"
        else:
            assert status == "pending" or (escalated and refund["reason"]), "unknown, and nobody was told"
            assert cannot_pay or not cancels or shipment == "cancelled", "reinstated while it could still be paid"
    if paid:
        assert paid[0][1] == amount and paid[0][0] in [r["idempotency_key"] for r in found if r["status"] != "failed"]
    elif not [r for r in found if r["status"] != "failed"]:
        assert order == "open"
        told = one(db, "SELECT 1 FROM escalations WHERE order_id = ? AND status = 'open'", order_id)
        assert shipment == shipment_was or told, "left cancelled in silence"
    return [refund["status"] for refund in found]


# --- Crash at every point ---------------------------------------------------

# What goes wrong while the demo's chaos switch is on. "busy": a 503. "lost": it never arrives.
# "silent": it is carried out but the reply is lost. "refused": they say no.
SCENARIOS = [
    ("ORD-1002", {"pay": "refused"}),
    ("ORD-1002", {"pay": "lost", "payment_status": "lost"}),
    ("ORD-1002", {"pay": "busy", "void_payment": "lost"}),
    ("ORD-3006", {"pay": "lost"}),
    ("ORD-3006", {"pay": "refused"}),
    ("ORD-3006", {"pay": "silent", "payment_status": "lost"}),
    ("ORD-3006", {"pay": "lost", "payment_status": "lost", "void_payment": "lost"}),
    ("ORD-3006", {"pay": "busy", "void_payment": "silent"}),
    ("ORD-3006", {"cancel_shipment": "refused"}),
    ("ORD-3006", {"cancel_shipment": "silent"}),
    ("ORD-3006", {"pay": "busy", "reinstate_shipment": "lost"}),
    ("ORD-5030", {}),  # the demo's own chaos on these two
    ("ORD-5040", {}),
]
REPLIES = {"busy": "unavailable", "lost": "timeout", "silent": "timeout", "refused": "refused"}


class Crash(BaseException):
    """The process dying. Not an Exception, so nothing in the app may catch it."""


class Process:
    """The app's connection. Every write, and both sides of every provider call, is a numbered point.

    The moment after one write is the moment before the next, so a write needs only one point.
    """

    def __init__(self, db, look, at=0, event=None):
        self.db, self.look, self.at, self.event = db, look, at, event
        self.points, self.dead = 0, False

    def point(self):
        if self.dead:
            raise Crash  # a dead process can't even roll back
        self.points += 1
        assert self.points < 200, "it never stops"
        if not self.db.in_transaction:  # inside one, nothing has been saved since the last look
            self.look(self.db)
        if self.points == self.at:
            self.event(self)

    def execute(self, sql, args=()):
        if not sql.startswith(("SELECT", "PRAGMA")):
            self.point()
        return self.db.execute(sql, args)


def crash(app):
    app.dead = True
    raise Crash


def switch(app):
    """The outage ends, or starts again."""
    app.db.execute("UPDATE demo SET chaos = 1 - chaos")


def late_payment(app):
    """A payment request that was sent earlier, and thought lost, reaches the company now."""
    for sent in app.db.execute("SELECT * FROM refunds WHERE attempts > 0 AND approval_id IS NOT NULL").fetchall():
        real["pay"](app.db, sent["order_id"], sent["idempotency_key"], sent["amount_paise"])


def carry_on(app):
    """What the app would do next: approve, recover after a restart, or "Check again"."""
    refund = one(app, "SELECT id, status FROM refunds WHERE approval_id = 1")
    if refund is None:
        refunds.approve(app, 1)
    elif refund[1] == "pending":
        refunds.recover(app)
    elif refund[1] == "unknown":
        refunds.check_again(app, refund[0])


def situation(db, order_id):
    """Everything the next step can depend on, leaving out times and wording."""
    return one(db, "SELECT r.status, r.step, r.attempts, o.status, s.status, p.status, p.amount_paise,"
                   " min(p.requests, 2), (SELECT count(*) FROM escalations WHERE status = 'open'),"
                   " (SELECT status FROM approvals WHERE id = 1), (SELECT chaos FROM demo)"
                   " FROM orders o JOIN shipments s ON s.order_id = o.id"
                   " LEFT JOIN refunds r ON r.order_id = o.id LEFT JOIN provider_payments p ON p.order_id = o.id"
                   " WHERE o.id = ?", order_id)


@pytest.fixture
def connect(var, monkeypatch):
    """The same database held in memory, because the search opens it many thousands of times.

    SQLite still treats it as a file, with separate connections and locks. Real files are tested below.
    """
    def new():
        db = sqlite3.connect("file:/search?vfs=memdb", uri=True, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db
    with closing(new()) as kept, closing(sqlite3.connect(var / "seed.db")) as seed:
        seed.backup(kept)
        monkeypatch.setattr(provider, "connect", lambda path: new())
        yield new


@pytest.mark.parametrize("order_id, outage", SCENARIOS, ids=str)
def test_nothing_breaks_it_at_any_point(connect, monkeypatch, order_id, outage):
    """A crash leaves behind the database exactly as it was. So keep a copy at every point, and carry on
    from each different copy, until no new one turns up."""
    found, waiting, calls = {}, [], []

    def look(db):
        now = situation(db, order_id)
        if now not in found:
            check(db, order_id, shipment_was, amount)
            found[now] = db.serialize()
            waiting.append(now)
        return now

    def wrap(name):
        @functools.wraps(real[name])
        def call(app, *args):
            app.point()
            calls.append(app.points)
            fault = outage.get(name) if one(app, "SELECT chaos FROM demo") == (1,) else None
            reply = real[name](app, *args) if fault in (None, "silent") else None
            app.point()
            return ProviderReply(result=REPLIES[fault]) if fault else reply
        monkeypatch.setattr(provider, name, call)

    def run(start, action, at=0, event=None):
        """Reopen a copy and do one thing with it. Returns the number of points and where it ended."""
        with closing(sqlite3.connect(":memory:")) as copy, closing(connect()) as db:
            copy.deserialize(found[start])
            copy.backup(db)
        app, copies = Process(connect(), look, at, event), set(found)
        try:
            action(app)
        except Crash:
            app.db.close()
            app.db = connect()
            assert situation(app.db, order_id) in copies, "a real crash left something the copies missed"
        end = look(app.db)
        app.db.close()
        return app.points, end

    with closing(connect()) as db:
        shipment_was, = one(db, "SELECT status FROM shipments WHERE order_id = ?", order_id)
        amount = propose(db, order_id).decision.amount_paise
        db.execute("UPDATE demo SET chaos = 1")
        start = look(db)
    for name in CALLS:
        wrap(name)
    while waiting:
        saved = waiting.pop()
        calls.clear()
        points, end = run(saved, carry_on)
        assert end[0] != "pending"
        if not saved[-1]:
            assert end[0] in ("succeeded", "failed"), "nothing is wrong any more, so the answer must be known"
        for at in list(calls):  # only the company can notice these two, so just before each call is enough
            run(saved, carry_on, at, late_payment)
            run(saved, carry_on, at, switch)
        run(saved, late_payment)
        run(saved, switch)
        if saved == start or not outage:  # die for real as well, to show the copies are the same thing
            for at in range(1, points + 1):
                run(saved, carry_on, at, crash)


KILL = """
import os, sys
from pathlib import Path
from app import db, provider, refunds
module, name, when = sys.argv[2:]
target = {"provider": provider, "refunds": refunds}[module]
real = getattr(target, name)
def die(*args, **columns):
    if when == "after":
        real(*args, **columns)
    if when != "settling" or "status" in columns:
        os._exit(9)
    real(*args, **columns)
setattr(target, name, die)
refunds.approve(db.connect(Path(sys.argv[1])), 1)
"""


@pytest.mark.parametrize("module, name, when, attempts", [
    ("provider", "cancel_shipment", "after", 1),
    ("provider", "pay", "before", 2),
    ("provider", "pay", "after", 1),
    ("provider", "_record", "after", 2),   # inside the payment company's own transaction, so not saved
    ("refunds", "_save", "settling", 1),   # inside ours: paid, but we had not written it down
])
def test_a_killed_process_recovers_from_the_file(db, module, name, when, attempts):
    propose(db, "ORD-3006")
    path = Path(one(db, "PRAGMA database_list")[2])
    db.close()
    killed = subprocess.run([sys.executable, "-c", KILL, path, module, name, when], cwd=Path(__file__).parent.parent)
    assert killed.returncode == 9
    with closing(provider.connect(path)) as reopened:
        assert check(reopened, "ORD-3006", "in_transit", 2399000) == ["pending"]
        [refund] = refunds.recover(reopened)
        assert (refund.status, refund.attempts) == ("succeeded", attempts)
        assert check(reopened, "ORD-3006", "in_transit", 2399000) == ["succeeded"]


def test_a_payment_that_lands_after_a_second_refund_still_pays_nothing(db, monkeypatch):
    """The first refund's request is delayed until its key is void, the shipment is back and a new refund is paid."""
    propose(db, "ORD-3006")
    with monkeypatch.context() as outage:
        outage.setattr(provider, "pay", lambda *args: ProviderReply(result="timeout"))
        failed = refunds.approve(db, 1)
    late = ("ORD-3006", "approval-1", failed.amount_paise)
    assert (failed.status, provider.pay(db, *late).payment) == ("failed", "voided")
    assert refunds.approve(db, propose(db, "ORD-3006").id).status == "succeeded"
    assert provider.pay(db, *late).payment == "voided"
    assert check(db, "ORD-3006", "in_transit", 2399000) == ["failed", "succeeded"]


def test_a_crash_uses_up_an_attempt(db, monkeypatch):
    """ORD-5030 is paid on the third request. Lose one to a crash and it fails cleanly: nobody is paid, and the
    order can be tried again. Counting it anyway is what keeps 3 the limit however often the app crashes."""
    db.execute("UPDATE demo SET chaos = 1")
    propose(db, "ORD-5030")
    with monkeypatch.context() as dying, pytest.raises(Crash):
        def die(*args):
            raise Crash
        dying.setattr(provider, "pay", die)
        refunds.approve(db, 1)
    [refund] = refunds.recover(db)
    assert (refund.status, refund.attempts) == ("failed", 3)
    assert check(db, "ORD-5030", "delivered", 219900) == ["failed"]
    assert refunds.approve(db, propose(db, "ORD-5030").id).status == "succeeded"
    assert check(db, "ORD-5030", "delivered", 219900) == ["failed", "succeeded"]


# --- Everyone clicks at once ------------------------------------------------

class Page:
    """One visitor whose clicks can arrive at the same moment, each on its own thread."""

    def __init__(self, browser):
        self.browser, self.cookies = browser, None
        first = browser()
        first.get("/api/state")
        self.cookies = first.cookies

    def click(self, path, body=None):
        tab = self.browser()
        tab.cookies = self.cookies
        return tab.get(path) if body is None else tab.post(path, json=body)

    def at_once(self, *clicks, stagger=0.0):
        """Each click is (path,) to read a page or (path, body) to post. Click number i waits i * stagger."""
        ready = Barrier(len(clicks))

        def go(number, click):
            ready.wait()
            time.sleep(number * stagger)
            return self.click(*click)
        with ThreadPoolExecutor(len(clicks)) as pool:
            return list(pool.map(go, range(len(clicks)), clicks))

    def propose(self, order_id) -> tuple[int, int]:
        ticket = self.click("/api/tickets", {}).json()["id"]
        return ticket, self.click("/api/chat", {"ticket_id": ticket, "text": order_id}).json()["approval"]["id"]

    def check(self, order_id, shipment_was, amount):
        with closing(sandbox.connect(self.cookies[main.COOKIE])) as db:
            return check(db, order_id, shipment_was, amount)

    def notices(self):
        return [m["text"] for m in self.click("/api/state").json()["ticket"]["messages"] if m["role"] == "notice"]


@pytest.fixture
def page(browser, monkeypatch):
    """Chat only proposes the order named in the message, and payments are slow enough to be interrupted."""
    def run_turn(db, ticket_id, text, only=None):
        answer = refunds.propose(db, ticket_id, text)
        return TurnResult(turn_id="t", ticket_id=ticket_id, text="ok", provider="scripted",
                          approval=answer if isinstance(answer, Approval) else None)

    @functools.wraps(provider.pay)
    def slow_pay(*args):
        time.sleep(0.01)
        reply = real["pay"](*args)
        time.sleep(0.01)
        return reply
    monkeypatch.setattr(agent, "run_turn", run_turn)
    monkeypatch.setattr(provider, "pay", slow_pay)
    monkeypatch.setattr(main, "_recent", main.defaultdict(main.deque))
    monkeypatch.setattr(main, "SESSION_LIMIT", (1000, 60))
    return Page(browser)


STATE = ("/api/state",)


def test_many_approve_clicks_make_one_payment(page):
    _, approval = page.propose("ORD-3006")
    approve = (f"/api/approvals/{approval}/approve", {})
    replies = page.at_once(*[approve, STATE] * 5)
    assert {r.status_code for r in replies} == {200}
    assert len({r.json()["id"] for r in replies[::2]}) == 1
    assert {r.json()["status"] for r in replies[::2]} == {"succeeded"}
    assert page.check("ORD-3006", "in_transit", 2399000) == ["succeeded"]
    assert len(page.notices()) == 1


@pytest.mark.parametrize("rival", ["reject", "new ticket", "same order again", "another order"])
@pytest.mark.parametrize("stagger", [0, 0.004, 0.012])
def test_approve_against_something_that_closes_the_approval(page, rival, stagger):
    ticket, approval = page.propose("ORD-1002")
    approve = (f"/api/approvals/{approval}/approve", {})
    other = {"reject": (f"/api/approvals/{approval}/reject", {}), "new ticket": ("/api/tickets", {}),
             "same order again": ("/api/chat", {"ticket_id": ticket, "text": "ORD-1002"}),
             "another order": ("/api/chat", {"ticket_id": ticket, "text": "ORD-1003"})}[rival]
    for clicks in ([other, approve, STATE, approve], [approve, other, STATE, approve]):
        replies = page.at_once(*clicks, stagger=stagger)
        codes = {r.status_code for r in replies}
        assert codes <= {200, 409}, [r.text for r in replies if r.status_code not in (200, 409)]
        won = [r.json()["id"] for click, r in zip(clicks, replies) if click == approve and r.status_code == 200]
        statuses = page.check("ORD-1002", "delivered", 680000)
        assert statuses == ["succeeded"] * bool(won)
        assert page.check("ORD-1003", "delivered", 720000) == []  # nobody approved that one


def test_many_check_again_clicks_settle_it_once(page):
    page.click("/api/chaos", {"on": True})
    _, approval = page.propose("ORD-5040")
    refund = page.click(f"/api/approvals/{approval}/approve", {}).json()
    assert refund["status"] == "unknown"
    again = (f"/api/refunds/{refund['id']}/check", {})
    replies = page.at_once(*[again, STATE] * 3, ("/api/chaos", {"on": False}), *[again, STATE] * 3)
    assert {r.status_code for r in replies} == {200}
    assert page.click(*again).json()["status"] == "succeeded"
    assert page.check("ORD-5040", "in_transit", 349900) == ["succeeded"]
    assert sum("succeeded" in text for text in page.notices()) == 1


def test_everyone_reopens_the_page_after_a_crash(page, monkeypatch):
    _, approval = page.propose("ORD-3006")
    approve = f"/api/approvals/{approval}/approve"
    with closing(sandbox.connect(page.cookies[main.COOKIE])) as db, monkeypatch.context() as dying:
        def die(*args):
            real["pay"](*args)
            raise Crash
        dying.setattr(provider, "pay", die)
        with pytest.raises(Crash):
            refunds.approve(db, approval)
        refund, = one(db, "SELECT id FROM refunds WHERE approval_id = ?", approval)
    replies = page.at_once(*[STATE, (approve, {}), (f"/api/refunds/{refund}/check", {})] * 4)
    assert {r.status_code for r in replies} == {200}
    page.click(*STATE)
    assert page.check("ORD-3006", "in_transit", 2399000) == ["succeeded"]
    assert len(page.notices()) == 1
