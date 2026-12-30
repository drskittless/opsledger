"""Types shared by every module. Frozen at Gate 1. Meanings: docs/SPEC.md."""

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# "Today" for policy rules. Fixed so results never drift (decision 13).
TODAY = date(2026, 12, 31)

Action = Literal["refund", "cancel_and_refund"]
Outcome = Literal["refund", "deny", "escalate"]
RefundStatus = Literal["pending", "succeeded", "failed", "unknown"]
RefundStep = Literal["created", "cancel_sent", "cancel_done", "pay_sent",
                     "void_sent", "void_done", "reinstate_sent", "done"]
ShipmentStatus = Literal["processing", "in_transit", "delivered", "lost", "cancelled"]
RaisedBy = Literal["customer", "staff"]
Preset = Literal["chaos", "conflict", "injection"]
Provider = Literal["gemini", "groq", "scripted"]

OrderId = Annotated[str, StringConstraints(pattern=r"^ORD-\d{4}$")]


class Model(BaseModel):
    """Read-only, and rejects fields nobody declared."""
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- Rules engine -----------------------------------------------------------

class OrderFacts(Model):
    """Everything the rules may look at. No free text, so a note cannot reach them."""
    order_id: OrderId
    placed_on: date
    total_paise: int
    tier: Literal["standard", "enterprise"]
    region: Literal["standard", "remote"]
    account_on_hold: bool
    order_on_hold: bool
    shipment_status: ShipmentStatus
    delivered_on: date | None
    defect_verified: bool
    live_refund: RefundStatus | None  # status of a refund that is not 'failed', if any


class RuleRef(Model):
    """One rule that applied, and where it is written down."""
    rule_id: str   # e.g. FEE_STD
    doc: str       # e.g. Restocking Fees
    section: str   # e.g. 2.1
    summary: str   # one line for the screen

    @property
    def citation(self) -> str:
        return f"[{self.doc} {self.section}]"


class Decision(Model):
    """The engine's answer. Amounts are None unless the outcome is 'refund'."""
    order_id: OrderId
    outcome: Outcome
    reason: str
    action: Action | None = None
    total_paise: int
    fee_percent: int | None = None
    fee_paise: int | None = None
    amount_paise: int | None = None
    steps: list[str] = []            # shown in the pop-up, in order
    winning: list[RuleRef]
    overridden: list[RuleRef] = []
    rules_version: str


# --- Records ----------------------------------------------------------------

class Approval(Model):
    id: int
    ticket_id: int
    order_id: OrderId
    decision: Decision
    status: Literal["open", "used", "rejected", "voided"]
    closed_reason: str | None
    expires_at: str


class Refund(Model):
    id: int
    order_id: OrderId
    approval_id: int | None
    action: Action
    amount_paise: int
    status: RefundStatus
    step: RefundStep
    attempts: int
    reason: str | None
    created_at: str


class Escalation(Model):
    id: int
    ticket_id: int | None
    order_id: OrderId | None
    refund_id: int | None
    reason: str
    status: Literal["open", "resolved"]


class ApprovalClosed(Exception):
    """The approval can't be used. str(error) is safe to show the user."""


# --- Fake providers ---------------------------------------------------------

class ProviderReply(Model):
    """result says what happened to our request; payment is what the provider knows about the key.

    'timeout' means unknown, never failed.
    """
    result: Literal["ok", "refused", "unavailable", "timeout"]
    payment: Literal["paid", "not_found", "voided"] | None = None


# --- Search -----------------------------------------------------------------

class Section(Model):
    doc: str
    section: str
    heading: str
    text: str
    score: float  # higher is a better match

    @property
    def citation(self) -> str:
        return f"[{self.doc} {self.section}]"


# --- Tool arguments: strict, so "1002" or an extra amount field is rejected -----

class ToolArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class SearchArgs(ToolArgs):
    query: str = Field(min_length=2, max_length=300)


class OrderArgs(ToolArgs):
    """For lookup_order, check_eligibility and propose_refund. There is no amount field."""
    order_id: OrderId


class EscalateArgs(ToolArgs):
    reason: str = Field(min_length=3, max_length=500)
    order_id: OrderId | None = None


# --- LLM --------------------------------------------------------------------

class ToolCall(Model):
    id: str
    name: str
    arguments: str  # raw JSON from the model, not yet validated


class LLMReply(Model):
    text: str
    tool_calls: list[ToolCall]
    message: dict[str, Any]  # the assistant message untouched. Send this back, not a rebuilt copy
    provider: Provider
    model: str
    input_tokens: int
    output_tokens: int       # includes thinking tokens
    latency_ms: int


class LLMUnavailable(Exception):
    """The provider gave no usable reply. Try the next one, but only between user messages."""

    def __init__(self, detail: str, quota: bool = False):
        super().__init__(detail)
        self.quota = quota


class TurnResult(Model):
    turn_id: str
    ticket_id: int
    text: str
    decision: Decision | None = None
    approval: Approval | None = None
    escalation: Escalation | None = None
    provider: Provider


# --- API requests and responses -----------------------------------------------

class TicketIn(ToolArgs):
    preset: Preset | None = None
    raised_by: RaisedBy = "customer"


class ChatIn(ToolArgs):
    ticket_id: int
    text: str = Field(min_length=1, max_length=2000)


class ChaosIn(ToolArgs):
    on: bool


class OrderRow(Model):
    id: OrderId
    customer: str
    item: str
    placed_on: str
    delivered_on: str | None
    total_paise: int
    status: Literal["open", "cancelled", "refunded"]
    shipment_status: ShipmentStatus


class MessageOut(Model):
    role: Literal["user", "assistant", "notice"]
    text: str


class TicketOut(Model):
    id: int
    raised_by: RaisedBy
    raised_by_name: str
    subject: str
    preset: Preset | None
    messages: list[MessageOut]


class StateOut(Model):
    """Everything the page draws. It asks for this again after every action."""
    today: date
    chaos: bool
    provider: Provider
    was_reset: bool           # the visitor had a copy, but the host lost it
    ticket: TicketOut | None  # the newest ticket
    approval: Approval | None
    orders: list[OrderRow]
    refunds: list[Refund]
    escalations: list[Escalation]
