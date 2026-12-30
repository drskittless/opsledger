"""Routes, the session cookie and request checks."""

import os
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import llm, sandbox
from app.models import (TODAY, Approval, ChaosIn, Decision, Escalation, MessageOut, OrderRow, Refund,
                        StateOut, TicketOut)
from data import seed

load_dotenv()  # local .env only. On Render the keys are already in the environment

STATIC = Path(__file__).parent / "static"
COOKIE = "opsledger_session"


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
        origin = urlsplit(request.headers.get("origin", "")).netloc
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
