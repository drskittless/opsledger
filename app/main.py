"""Routes, the session cookie and request checks."""

import os
import sqlite3
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path as FilePath
from threading import Lock
from typing import Annotated
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Path, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import agent, llm, refunds, sandbox
from app.db import now, transaction
from app.models import (TODAY, Approval, ApprovalClosed, ChatIn, ChaosIn, Decision, Escalation, MessageOut,
                        OrderRow, Refund, StateOut, TicketIn, TicketOut, TurnResult)
from data import seed

load_dotenv()  # local .env only. On Render the keys are already in the environment

STATIC = FilePath(__file__).parent / "static"
COOKIE = "opsledger_session"
MAX_ID = 2**63 - 1  # the largest number SQLite can hold
RecordId = Annotated[int, Path(ge=1, le=MAX_ID)]
# Chat messages allowed as (count, seconds). They protect the small free model quota we all share.
SESSION_LIMIT = (8, 60)
ADDRESS_LIMIT = (60, 3600)

_recent: defaultdict[str, deque[float]] = defaultdict(deque)  # when each session or address last chatted
_chatting: set[str] = set()                                   # sessions with a reply in progress
_chat_guard = Lock()                                          # protects the two above


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    seed.build(sandbox.VAR / "seed.db")
    yield


app = FastAPI(title="OpsLedger", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def check_request(request: Request, call_next) -> Response:
    """Every POST must be JSON from our own page, so another site can't click Approve for you."""
    if request.method == "POST":
        try:
            origin = urlsplit(request.headers.get("origin", "")).netloc
        except ValueError:  # not a URL at all, such as "https://["
            origin = ""
        if not origin or origin != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-site request refused."}, 403)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return JSONResponse({"detail": "Send JSON."}, 415)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
def invalid_request(_: Request, __: RequestValidationError) -> JSONResponse:
    """The default reply repeats the input, which fails for input that JSON can't hold (NaN, half a character)."""
    return JSONResponse({"detail": "That request was not valid."}, 422)


def visitor_db(request: Request) -> Iterator[sqlite3.Connection]:
    """This visitor's database. A missing copy means the host restarted, so nothing is done to it."""
    sandbox_id = request.cookies.get(COOKIE)
    if not sandbox.exists(sandbox_id):
        raise HTTPException(409, "The demo was reset by the host. Reload the page.")
    db = sandbox.connect(sandbox_id)
    try:
        yield db
    finally:
        db.close()


VisitorDb = Annotated[sqlite3.Connection, Depends(visitor_db)]


@app.get("/")
def page() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "commit": os.environ.get("RENDER_GIT_COMMIT", "local")[:7]}


@app.get("/api/state")
def get_state(request: Request, response: Response) -> StateOut:
    sandbox_id = request.cookies.get(COOKIE)
    was_reset = False
    if not sandbox.exists(sandbox_id):
        was_reset = sandbox.is_valid(sandbox_id)  # they had a copy, and the host lost it
        sandbox_id = _new_sandbox(request, response)
    db = sandbox.connect(sandbox_id)
    try:
        # A pending refund while nobody holds the lock means a crash cut it short, so finish it now.
        lock = sandbox.lock(sandbox_id)
        if lock.acquire(blocking=False):
            try:
                for refund in refunds.recover(db):
                    _tell(db, refund)
            finally:
                lock.release()
        return _state(db, was_reset)
    finally:
        db.close()


@app.post("/api/reset")
def reset(request: Request, response: Response) -> dict[str, bool]:
    """A new ID and a fresh copy. The old file is left to expire, never wiped while in use."""
    _new_sandbox(request, response)
    return {"ok": True}


@app.post("/api/chaos")
def set_chaos(body: ChaosIn, db: VisitorDb) -> dict[str, bool]:
    db.execute("UPDATE demo SET chaos = ?", (body.on,))
    return {"chaos": body.on}


@app.post("/api/tickets")
def open_ticket(body: TicketIn, request: Request, db: VisitorDb) -> TicketOut:
    """A preset's subject is also its first chat message. The page sends it like any other message."""
    if request.cookies[COOKIE] in _chatting:  # its reply could still open an approval on the old ticket
        raise HTTPException(409, "Still working on your last message.")
    raised_by, name, subject = body.raised_by, f"Demo {body.raised_by}", "New request"
    if body.preset:
        preset = llm.PRESETS[body.preset]
        raised_by, name, subject = preset.raised_by, preset.raised_by_name, preset.text
    refunds.void_open(db, "A new ticket was opened.")
    with transaction(db):
        if body.preset == "chaos":
            db.execute("UPDATE demo SET chaos = 1")
        db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, preset, created_at)"
                   " VALUES (?, ?, ?, ?, ?)", (raised_by, name, subject, body.preset, now()))
    return _newest_ticket(db)


@app.post("/api/chat")
def chat(body: ChatIn, request: Request, db: VisitorDb) -> TurnResult:
    if abs(body.ticket_id) > MAX_ID or not db.execute(
            "SELECT 1 FROM tickets WHERE id = ?", (body.ticket_id,)).fetchone():
        raise HTTPException(404, "There is no such ticket.")
    session = request.cookies[COOKIE]
    _start_chat(session, request.client.host if request.client else "unknown")
    try:
        return agent.run_turn(db, body.ticket_id, body.text)
    finally:
        _chatting.discard(session)


@app.post("/api/approvals/{approval_id}/approve")
def approve(approval_id: RecordId, request: Request, db: VisitorDb) -> Refund:
    """The only way a refund starts. A second click waits for the first, then gets the same refund."""
    with sandbox.lock(request.cookies[COOKIE]):
        first_click = _approval_status(db, approval_id) == "open"
        try:
            refund = refunds.approve(db, approval_id)
        except ApprovalClosed as error:
            raise HTTPException(409, str(error)) from error
        if first_click:
            _tell(db, refund)
    return refund


@app.post("/api/approvals/{approval_id}/reject")
def reject(approval_id: RecordId, request: Request, db: VisitorDb) -> Approval:
    with sandbox.lock(request.cookies[COOKIE]):
        _approval_status(db, approval_id)
        try:
            approval = refunds.reject(db, approval_id)
        except ApprovalClosed as error:
            raise HTTPException(409, str(error)) from error
        _notice(db, approval.ticket_id, f"The refund for {approval.order_id} was rejected. Nothing was changed.")
    return approval


@app.post("/api/refunds/{refund_id}/check")
def check_again(refund_id: RecordId, request: Request, db: VisitorDb) -> Refund:
    with sandbox.lock(request.cookies[COOKIE]):
        row = db.execute("SELECT status FROM refunds WHERE id = ?", (refund_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "There is no such refund.")
        refund = refunds.check_again(db, refund_id)
        if row["status"] == "unknown":
            _tell(db, refund)
    return refund


def _start_chat(session: str, address: str) -> None:
    """Refuse a second message while one is being answered, and too many in a row."""
    with _chat_guard:
        if session in _chatting:
            raise HTTPException(409, "Still working on your last message.")
        clock = time.monotonic()
        limits = {f"session {session}": SESSION_LIMIT, f"address {address}": ADDRESS_LIMIT}
        for key in [k for k, times in _recent.items() if clock - times[-1] > ADDRESS_LIMIT[1]]:
            del _recent[key]  # quiet for an hour: forget it, so this never grows without end
        for key, (count, seconds) in limits.items():
            if sum(clock - sent < seconds for sent in _recent.get(key, ())) >= count:
                raise HTTPException(429, "Too many messages. Please wait a little and try again.")
        for key, (count, _) in limits.items():
            _recent[key].append(clock)
            while len(_recent[key]) > count:
                _recent[key].popleft()
        _chatting.add(session)


def _approval_status(db: sqlite3.Connection, approval_id: int) -> str:
    row = db.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "There is no such approval.")
    return row["status"]


def _tell(db: sqlite3.Connection, refund: Refund) -> None:
    """Say in the ticket how a refund ended. Written by code, so it can't claim more than happened."""
    text = {
        "succeeded": f"The refund for {refund.order_id} succeeded with one payment.",
        "failed": f"The refund for {refund.order_id} failed and nothing was paid. {refund.reason or ''}",
        "unknown": f"The refund for {refund.order_id} is unknown, not failed: the payment company has not "
                   "confirmed it. It was escalated, and a second refund is blocked until \"Check again\" settles it.",
        "pending": f"The refund for {refund.order_id} is still in progress.",
    }[refund.status]
    ticket = db.execute("SELECT ticket_id FROM approvals WHERE id = ?", (refund.approval_id,)).fetchone()
    if ticket:
        _notice(db, ticket["ticket_id"], text.strip())


def _notice(db: sqlite3.Connection, ticket_id: int, text: str) -> None:
    db.execute("INSERT INTO messages (ticket_id, role, text, created_at) VALUES (?, 'notice', ?, ?)",
               (ticket_id, text, now()))


def _new_sandbox(request: Request, response: Response) -> str:
    sandbox_id = sandbox.create()
    response.set_cookie(COOKIE, sandbox_id, max_age=sandbox.MAX_AGE_SECONDS, httponly=True,
                        samesite="lax", secure=request.url.scheme == "https")
    return sandbox_id


def _state(db: sqlite3.Connection, was_reset: bool) -> StateOut:
    orders = db.execute(
        """
        SELECT o.id, a.name AS customer, o.item, o.placed_on, s.delivered_on, o.total_paise,
               o.status, s.status AS shipment_status
        FROM orders o JOIN accounts a ON a.id = o.account_id JOIN shipments s ON s.order_id = o.id
        ORDER BY o.id
        """)
    refunds = db.execute(
        "SELECT id, order_id, approval_id, action, amount_paise, status, step, attempts, reason, created_at"
        " FROM refunds ORDER BY id DESC")
    escalations = db.execute(
        "SELECT id, ticket_id, order_id, refund_id, reason, status FROM escalations"
        " WHERE status = 'open' ORDER BY id DESC")
    return StateOut(
        today=TODAY,
        chaos=db.execute("SELECT chaos FROM demo").fetchone()["chaos"],
        provider=llm.current_provider(),
        was_reset=was_reset,
        ticket=_newest_ticket(db),
        approval=_open_approval(db),
        orders=[OrderRow(**row) for row in orders],
        refunds=[Refund(**row) for row in refunds],
        escalations=[Escalation(**row) for row in escalations],
    )


def _newest_ticket(db: sqlite3.Connection) -> TicketOut | None:
    ticket = db.execute("SELECT id, raised_by, raised_by_name, subject, preset FROM tickets"
                        " ORDER BY id DESC LIMIT 1").fetchone()
    if ticket is None:
        return None
    messages = db.execute("SELECT role, text FROM messages"
                          " WHERE ticket_id = ? AND role <> 'tool' AND text <> '' ORDER BY id", (ticket["id"],))
    return TicketOut(**ticket, messages=[MessageOut(**row) for row in messages])


def _open_approval(db: sqlite3.Connection) -> Approval | None:
    row = db.execute("SELECT id, ticket_id, order_id, decision, status, closed_reason, expires_at"
                     " FROM approvals WHERE status = 'open'").fetchone()
    if row is None:
        return None
    return Approval(**{**dict(row), "decision": Decision.model_validate_json(row["decision"])})
