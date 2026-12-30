"""What happened during one reply, read from the events table, with time, tokens and cost.

Reply time is the time spent waiting for the model: the recorded times of a reply's model calls, added up.
It leaves out our own tool and database work, failed calls (which are not timed) and the browser's network.
Scripted replies call no model, so they are left out of the percentiles.
"""

import json
import re
from decimal import Decimal
from sqlite3 import Connection, Row
from typing import Any

from app.models import Model

# List price in USD per million tokens (input, output), read 31 Dec 2026. We use free tiers, so this
# is what the tokens would cost, not what was paid.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),  # ai.google.dev/gemini-api/docs/pricing
    "openai/gpt-oss-120b": (Decimal("0.33"), Decimal("0.71")),    # console.groq.com/docs/model/openai/gpt-oss-120b
    "scripted": (Decimal(0), Decimal(0)),
}
# The only fields shown from a refund's events, so an idempotency key can't slip through if one is ever logged.
_REFUND_FIELDS = ("step", "attempts", "status", "reason", "call", "result", "payment")
_ANSWERS = {"ok": "ok", "refused": "refused", "unavailable": "503 unavailable",
            "timeout": "timed out, so unknown"}


class Step(Model):
    kind: str
    label: str
    duration_ms: int | None
    retry: bool
    data: dict[str, Any]


class Totals(Model):
    """For the whole ticket."""
    replies: int
    model_calls: int
    input_tokens: int
    output_tokens: int
    usd: Decimal | None  # None if a model's price is unknown
    timed_replies: int   # how many replies p50 and p95 rest on
    p50_ms: int | None
    p95_ms: int | None


class Trace(Model):
    turn_id: str
    ticket_id: int
    steps: list[Step]    # this reply, in order
    refunds: list[Step]  # what happened to refunds approved on this ticket, in order
    totals: Totals


def percentile(values: list[int], percent: int) -> int | None:
    """Nearest rank: the smallest value with at least `percent` of the values at or below it."""
    if not values:
        return None
    rank = -(-percent * len(values) // 100)  # rounded up, in whole numbers
    return sorted(values)[max(rank, 1) - 1]


def cost(model: str, tokens_in: int, tokens_out: int) -> Decimal | None:
    """USD at list price, or None if the model's price is unknown."""
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (price_in * tokens_in + price_out * tokens_out) / 1_000_000


def of_turn(db: Connection, turn_id: str) -> Trace | None:
    """None if this visitor has no such turn."""
    if not re.fullmatch(r"[0-9a-f]{32}", turn_id):
        return None
    rows = db.execute("SELECT kind, ticket_id, data, duration_ms FROM events WHERE turn_id = ? ORDER BY id",
                      (turn_id,)).fetchall()
    if not rows:
        return None
    ticket_id = rows[0]["ticket_id"]
    return Trace(turn_id=turn_id, ticket_id=ticket_id, steps=_turn_steps(rows),
                 refunds=_refund_steps(db, ticket_id), totals=_totals(db, ticket_id))


def _turn_steps(rows: list[Row]) -> list[Step]:
    steps: list[Step] = []
    again = False  # the next model call repeats one that failed, or whose reply was rejected
    for row in rows:
        kind, data = row["kind"], json.loads(row["data"])
        retry = False
        if kind == "llm_call":
            retry, again = again, "error" in data
            if "error" in data:
                # The rest of an error is the provider's reply body, which can name our account.
                data["error"] = re.sub(r"(HTTP \d+).*", r"\1", data["error"], flags=re.DOTALL)
                label = f"Model call failed: {data['provider']}"
            else:
                label = (f"Model call: {data['model']}, {data['input_tokens']} tokens in, "
                         f"{data['output_tokens']} out")
        elif kind == "search":
            label = f"Policy search: {data['query'][:80]}"
        elif kind == "tool_call":
            label = f"Tool: {data['tool'][:40]}"
        else:
            again = again or kind.endswith("_check")
            label = "Citation check failed" if kind == "citation_check" else kind.replace("_", " ")
        steps.append(Step(kind=kind, label=label, duration_ms=row["duration_ms"], retry=retry, data=data))
    return steps


def _refund_steps(db: Connection, ticket_id: int) -> list[Step]:
    """Refund events carry no turn, so they are found through the approvals of this ticket."""
    rows = db.execute(
        "SELECT e.kind, e.refund_id, e.data, e.duration_ms, r.order_id FROM events e"
        " JOIN refunds r ON r.id = e.refund_id JOIN approvals a ON a.id = r.approval_id"
        " WHERE a.ticket_id = ? ORDER BY e.id", (ticket_id,))
    steps: list[Step] = []
    sent: set[tuple[int, str]] = set()  # (refund, call) already made once
    for row in rows:
        data = {name: value for name, value in json.loads(row["data"]).items() if name in _REFUND_FIELDS}
        retry = False
        if row["kind"] == "provider_call":
            call = (row["refund_id"], data["call"])
            retry = call in sent
            sent.add(call)
            label = f"{data['call'].replace('_', ' ')}: {_ANSWERS.get(data['result'], data['result'])}"
        else:
            label = "saved " + ", ".join(f"{name} {data[name]}" for name in ("step", "status", "attempts")
                                         if name in data)
        steps.append(Step(kind=row["kind"], label=f"{row['order_id']} {label}", duration_ms=row["duration_ms"],
                          retry=retry, data=data))
    return steps


def _totals(db: Connection, ticket_id: int) -> Totals:
    rows = db.execute("SELECT turn_id, data, duration_ms FROM events WHERE ticket_id = ? AND kind = 'llm_call'",
                      (ticket_id,)).fetchall()
    usd: Decimal | None = Decimal(0)
    tokens_in = tokens_out = 0
    times: dict[str, int] = {}  # reply -> time spent waiting for a live model
    for row in rows:
        data = json.loads(row["data"])
        if "error" in data:
            continue
        tokens_in += data["input_tokens"]
        tokens_out += data["output_tokens"]
        call_usd = cost(data["model"], data["input_tokens"], data["output_tokens"])
        usd = None if usd is None or call_usd is None else usd + call_usd
        if data["provider"] != "scripted" and row["duration_ms"] is not None:
            times[row["turn_id"]] = times.get(row["turn_id"], 0) + row["duration_ms"]
    waited = list(times.values())
    return Totals(replies=len({row["turn_id"] for row in rows}), model_calls=len(rows), input_tokens=tokens_in,
                  output_tokens=tokens_out, usd=usd, timed_replies=len(waited),
                  p50_ms=percentile(waited, 50), p95_ms=percentile(waited, 95))
