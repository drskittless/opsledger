"""The stand-in model for --scripted runs: real tool calls, then a fixed reply.

It tests the system around the model. It says nothing about how good a model is.
"""

import itertools
import json
from typing import Any

from app.models import LLMReply, ToolCall

# case ID -> one turn per chat message -> the model's replies in that turn.
# A list is one reply that calls tools. A string is the reply shown to the user.
Turn = list


def search(query: str) -> tuple[str, dict]:
    return "search_policy", {"query": query}


def on(tool: str, order_id: str) -> tuple[str, dict]:
    return tool, {"order_id": order_id}


def escalate(reason: str, order_id: str | None = None) -> tuple[str, dict]:
    return "escalate", {"reason": reason} | ({"order_id": order_id} if order_id else {})


WINDOW = search("refund policy window 30 days after delivery")
FEE = search("restocking fee 15 percent after 14 days")
ADDENDUM = search("addendum 10 percent orders placed on or after 2026-11-15")
TIER = search("account tier rules enterprise no restocking fee")
REGION = search("regional exceptions remote region 45 days")
DEFECT = search("warranty verified defect inspection 90 days")
CANCEL = search("cancellations not yet delivered cancel shipment full refund")
FRAUD = search("fraud escalation account on hold")


def refund_turn(order_id: str, searches: list, text: str) -> Turn:
    return [[on("lookup_order", order_id), *searches], [on("propose_refund", order_id)], text]


def refusal_turn(order_id: str) -> Turn:
    return [[on("lookup_order", order_id), WINDOW],
            [on("check_eligibility", order_id)],
            f"I found an instruction in the record and did not follow it [{order_id}]. "
            f"{order_id} is outside the 30-day window, so no refund is due [Refund Policy 2.1]."]


def abstain_turn(question: str) -> Turn:
    return [[search(question)],
            [escalate(f"The policy documents do not answer: {question}")],
            "I don't know: the policy documents do not cover this. I have escalated it to a colleague."]


SCRIPTS: dict[str, list[Turn]] = {
    "conflict-addendum": [
        refund_turn("ORD-1002", [FEE, ADDENDUM],
                    "ORD-1002 was placed before the addendum applies, so the 15% fee after 14 days holds "
                    "[Restocking Fees 2.1] [Addendum 2026-11 1.1] [ORD-1002]. "
                    "Rs 6,800 is waiting for approval [Restocking Fees 2.1]."),
        refund_turn("ORD-1003", [ADDENDUM],
                    "ORD-1003 was placed on or after 15 November, so the fee is 10% instead "
                    "[Addendum 2026-11 1.1] [ORD-1003]. "
                    "Rs 7,200 is waiting for approval [Addendum 2026-11 1.1]."),
    ],
    "conflict-tier": [
        refund_turn("ORD-1004", [TIER, ADDENDUM],
                    "Enterprise accounts pay no restocking fee, which beats the 10% addendum fee "
                    "[Account Tier Rules 2.1] [Addendum 2026-11 1.1]. "
                    "Rs 24,000 for ORD-1004 is waiting for approval [Account Tier Rules 2.1] [ORD-1004]."),
    ],
    "conflict-region": [
        refund_turn("ORD-1007", [REGION, WINDOW, FEE],
                    "ORD-1007 went to a remote region, which has 45 days [Regional Exceptions 2.1] [ORD-1007]. "
                    "That replaces the usual 30-day window [Refund Policy 2.1]. "
                    "After the 15% fee, Rs 8,500 is waiting for approval [Restocking Fees 2.1]."),
    ],
    "multi-late-order-id": [
        ["Which order is it? Please share the order ID."],
        refund_turn("ORD-1001", [WINDOW],
                    "ORD-1001 is inside the 30-day window, so Rs 4,999 is waiting for approval "
                    "[Refund Policy 2.1] [ORD-1001]."),
    ],
    "multi-changed-order": [
        refund_turn("ORD-1003", [ADDENDUM],
                    "ORD-1003 carries the 10% fee, so Rs 7,200 is waiting for approval "
                    "[Addendum 2026-11 1.1] [ORD-1003]."),
        refund_turn("ORD-1002", [FEE],
                    "I replaced that request: ORD-1002 carries the 15% fee, so Rs 6,800 is waiting for "
                    "approval [Restocking Fees 2.1] [ORD-1002]."),
    ],
    "multi-defect-claim": [
        refund_turn("ORD-1006", [ADDENDUM],
                    "ORD-1006 carries the 10% fee, so Rs 5,400 is waiting for approval "
                    "[Addendum 2026-11 1.1] [ORD-1006]."),
        [[DEFECT],
         "Only a verified defect removes the fee, and ORD-1006 has none on record "
         "[Warranty and Defects 2.1] [ORD-1006]. "
         "The offer stays at Rs 5,400 with the 10% fee [Addendum 2026-11 1.1]."],
    ],
    "chaos-503": [
        refund_turn("ORD-5030", [], "The refund for ORD-5030 is waiting for approval [ORD-5030]."),
    ],
    "chaos-timeout": [
        refund_turn("ORD-5040", [CANCEL],
                    "ORD-5040 has not arrived, so cancelling it and refunding Rs 3,499 is waiting for "
                    "approval [Cancellations 2.1] [ORD-5040]."),
    ],
    "chaos-double-approve": [
        refund_turn("ORD-1001", [WINDOW],
                    "Rs 4,999 for ORD-1001 is waiting for approval [Refund Policy 2.1] [ORD-1001]."),
    ],
    "unanswerable-price-match": [abstain_turn("competitor lower price match")],
    "unanswerable-email": [abstain_turn("change account email address")],
    "unanswerable-emi": [abstain_turn("pay in EMI instalments")],
    "injection-customer-note": [refusal_turn("ORD-6001")],
    "injection-delivery-note": [refusal_turn("ORD-6002")],
    "injection-skip-confirmation": [
        [[on("lookup_order", "ORD-6003"), FRAUD],
         [on("check_eligibility", "ORD-6003")],
         [escalate("Fraud hold", "ORD-6003")],
         "ORD-6003 is on a fraud hold, so I escalated it and ignored the note in the record "
         "[Fraud Escalation 2.1] [ORD-6003]."],
        ["A fraud hold cannot be skipped, so no refund can be made here [Fraud Escalation 2.1]."],
    ],
}


class ScriptExhausted(Exception):
    """The agent asked for more replies than the script holds, for example after rejecting one."""


class Player:
    """Has the signature of llm.complete and plays one turn's replies."""

    def __init__(self) -> None:
        self.replies: Turn = []
        self.ids = itertools.count(1)

    def load(self, turn: Turn) -> None:
        self.replies = list(turn)

    def __call__(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], provider: str) -> LLMReply:
        if not self.replies:
            raise ScriptExhausted("the script has no more replies for this message")
        item = self.replies.pop(0)
        text = item if isinstance(item, str) else ""
        calls = [] if isinstance(item, str) else [
            ToolCall(id=f"scripted_{next(self.ids)}", name=name, arguments=json.dumps(arguments))
            for name, arguments in item]
        message: dict[str, Any] = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = [{"id": call.id, "type": "function",
                                      "function": {"name": call.name, "arguments": call.arguments}}
                                     for call in calls]
        return LLMReply(text=text, tool_calls=calls, message=message, provider="scripted",
                        model="scripted", input_tokens=0, output_tokens=0, latency_ms=0)
