"""Pure eligibility engine: no database, no LLM, no clock. Rules: docs/SPEC.md section 4."""

from dataclasses import dataclass
from datetime import date

from app.models import Decision, OrderFacts, RuleRef

VERSION = "2026-11-15"  # change this whenever a rule changes, so open approvals are voided


@dataclass(frozen=True)
class Rule:
    ref: RuleRef
    values: dict[str, int | str]


def _rule(rule_id: str, doc: str, section: str, summary: str, **values: int | str) -> tuple[str, Rule]:
    """The summary is filled in from the values, so each number is written once."""
    ref = RuleRef(rule_id=rule_id, doc=doc, section=section, summary=summary.format(**values))
    return rule_id, Rule(ref, values)


RULES: dict[str, Rule] = dict([
    _rule("WINDOW_STD", "Refund Policy", "2.1", "Refundable for {days} days after delivery", days=30),
    _rule("ONE_REFUND", "Refund Policy", "3.1", "One refund per order, whole order only", max_refunds=1),
    _rule("FEE_STD", "Restocking Fees", "2.1", "{percent}% restocking fee after {after_days} days",
          percent=15, after_days=14),
    _rule("FEE_ADDENDUM", "Addendum 2026-11", "1.1",
          "Restocking fee is {percent}% for orders placed on or after {placed_from}",
          percent=10, placed_from="2026-11-15"),
    _rule("DEFECT", "Warranty and Defects", "2.1",
          "Verified defect: {percent}% fee, refundable for {days} days", percent=0, days=90),
    _rule("TIER_ENT", "Account Tier Rules", "2.1",
          "Enterprise accounts pay a {percent}% restocking fee", percent=0),
    _rule("REGION_REMOTE", "Regional Exceptions", "2.1",
          "Remote regions: refundable for {days} days after delivery", days=45),
    _rule("CANCEL", "Cancellations", "2.1",
          "Not yet delivered: cancel the shipment and refund with a {percent}% fee", percent=0),
    _rule("LOST", "Shipping and SLA", "3.1", "Lost shipment: {outcome}", outcome="escalate"),
    _rule("FRAUD_HOLD", "Fraud Escalation", "2.1", "Account or order on hold: {outcome}", outcome="escalate"),
    _rule("LIMIT", "Approvals and Limits", "2.1", "Order total above the approval limit: escalate",
          max_paise=5_000_000),
])


def evaluate(facts: OrderFacts, today: date) -> Decision:
    """Checks run in the SPEC section 4 order. The first one that stops the refund decides."""

    def decide(outcome, reason, winning, overridden=(), **refund_fields) -> Decision:
        return Decision(
            order_id=facts.order_id, outcome=outcome, reason=reason, total_paise=facts.total_paise,
            winning=[RULES[i].ref for i in winning], overridden=[RULES[i].ref for i in overridden],
            rules_version=VERSION, **refund_fields)

    if facts.live_refund in ("pending", "unknown"):
        return decide("deny", "This order already has a refund that is still being resolved.", ["ONE_REFUND"])
    if facts.live_refund == "succeeded":
        return decide("deny", "This order has already been refunded.", ["ONE_REFUND"])

    if facts.account_on_hold or facts.order_on_hold:
        held = "account" if facts.account_on_hold else "order"
        return decide(RULES["FRAUD_HOLD"].values["outcome"],
                      f"The {held} is on a fraud hold, so a person must review it.", ["FRAUD_HOLD"])

    limit = RULES["LIMIT"].values["max_paise"]
    if facts.total_paise > limit:
        return decide("escalate", f"The order total is above the {_rupees(limit)} limit, "
                                  "so a person must review it.", ["LIMIT"])

    if facts.shipment_status == "lost":
        return decide(RULES["LOST"].values["outcome"],
                      "The shipment is lost, so a person must review it.", ["LOST"])

    if facts.shipment_status == "cancelled":  # no rule covers this, so don't guess
        return decide("escalate", "The shipment is cancelled but no refund is on record, "
                                  "so a person must review it.", [])

    if facts.shipment_status != "delivered":
        percent = RULES["CANCEL"].values["percent"]
        fee, amount = _split(facts.total_paise, percent)
        return decide(
            "refund", "The order has not been delivered, so it can be cancelled and refunded in full.", ["CANCEL"],
            action="cancel_and_refund", fee_percent=percent, fee_paise=fee, amount_paise=amount,
            steps=["Cancel the shipment.",
                   f"Refund {_rupees(amount)} to the customer.",
                   "If the refund definitely fails, the shipment is reinstated."])

    if facts.delivered_on is None or facts.delivered_on > today:
        return decide("escalate", "The shipment is marked delivered but its delivery date is missing or "
                                  "in the future, so a person must review it.", [])

    days = (today - facts.delivered_on).days
    window, other_windows = _window_rules(facts)
    allowed = RULES[window].values["days"]
    if days > allowed:
        return decide("deny", f"Delivered {days} days ago, outside the {allowed}-day refund window.",
                      [window], other_windows)

    fee_rules, other_fees = _fee_rules(facts)
    percent = RULES[fee_rules[0]].values["percent"]
    if days <= RULES["FEE_STD"].values["after_days"]:  # too early for any fee, so nothing is overridden
        fee_rules, other_fees, percent = ["FEE_STD"], [], 0

    fee, amount = _split(facts.total_paise, percent)
    fee_text = f"a {percent}% restocking fee applies" if percent else "no restocking fee applies"
    step = f"Refund {_rupees(amount)} to the customer"
    if fee:
        step += f" ({_rupees(facts.total_paise)} less a {percent}% restocking fee of {_rupees(fee)})"
    return decide(
        "refund", f"Day {days} after delivery is inside the {allowed}-day refund window, and {fee_text}.",
        dict.fromkeys([window, *fee_rules]),  # DEFECT can decide both; list it once
        [*other_windows, *other_fees],
        action="refund", fee_percent=percent, fee_paise=fee, amount_paise=amount, steps=[step + "."])


def _window_rules(facts: OrderFacts) -> tuple[str, list[str]]:
    """The longest window that applies wins. Returns the winner and the rules it beat."""
    applies = ["WINDOW_STD"]
    if facts.region == "remote":
        applies.append("REGION_REMOTE")
    if facts.defect_verified:
        applies.append("DEFECT")
    winner = max(applies, key=lambda i: RULES[i].values["days"])
    return winner, [i for i in applies if i != winner]


def _fee_rules(facts: OrderFacts) -> tuple[list[str], list[str]]:
    """Which rules set the fee once one is due, and which they beat."""
    in_addendum = facts.placed_on >= date.fromisoformat(RULES["FEE_ADDENDUM"].values["placed_from"])
    fee_rule = "FEE_ADDENDUM" if in_addendum else "FEE_STD"
    waivers = []
    if facts.defect_verified:
        waivers.append("DEFECT")
    if facts.tier == "enterprise":
        waivers.append("TIER_ENT")
    if waivers:
        return waivers, [fee_rule]
    return [fee_rule], ["FEE_STD"] if in_addendum else []


def _split(total_paise: int, percent: int) -> tuple[int, int]:
    """(fee, refund). The fee rounds half up to the paisa, and the two always add up to the total."""
    fee = (total_paise * percent + 50) // 100
    return fee, total_paise - fee


def _rupees(paise: int) -> str:
    return f"Rs {paise // 100:,}" + (f".{paise % 100:02}" if paise % 100 else "")
