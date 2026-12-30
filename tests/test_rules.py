"""The rules engine: fixed orders, day and money boundaries, and which rule wins."""

from datetime import date, timedelta

import pytest

from app.models import TODAY, OrderFacts
from app.rules import RULES, evaluate


def facts(**changes) -> OrderFacts:
    """A plain delivered order (day 11, no fee) with some facts changed."""
    base = dict(order_id="ORD-1001", placed_on=date(2026, 12, 10), total_paise=499_900,
                tier="standard", region="standard", account_on_hold=False, order_on_hold=False,
                shipment_status="delivered", delivered_on=date(2026, 12, 20),
                defect_verified=False, live_refund=None)
    return OrderFacts(**base | changes)


def on_day(days: int, **changes) -> OrderFacts:
    """An order from before the addendum, delivered this many days ago."""
    return facts(**dict(placed_on=date(2026, 9, 1), delivered_on=TODAY - timedelta(days=days)) | changes)


def run(order: OrderFacts):
    return evaluate(order, TODAY)


def ids(refs) -> set[str]:
    return {ref.rule_id for ref in refs}


NOV, DEC = (lambda d: date(2026, 11, d)), (lambda d: date(2026, 12, d))

# order, facts, outcome, refund in paise, winning, overridden
FIXED_ORDERS = [
    ("ORD-1001", dict(), "refund", 499_900, {"WINDOW_STD", "FEE_STD"}, set()),
    ("ORD-1002", dict(placed_on=NOV(12), delivered_on=DEC(10), total_paise=800_000),
     "refund", 680_000, {"WINDOW_STD", "FEE_STD"}, set()),
    ("ORD-1003", dict(placed_on=NOV(20), delivered_on=DEC(10), total_paise=800_000),
     "refund", 720_000, {"WINDOW_STD", "FEE_ADDENDUM"}, {"FEE_STD"}),
    ("ORD-1004", dict(placed_on=NOV(20), delivered_on=DEC(10), total_paise=2_400_000, tier="enterprise"),
     "refund", 2_400_000, {"WINDOW_STD", "TIER_ENT"}, {"FEE_ADDENDUM"}),
    ("ORD-1005", dict(placed_on=NOV(10), delivered_on=NOV(20), total_paise=1_250_000, defect_verified=True),
     "refund", 1_250_000, {"DEFECT"}, {"WINDOW_STD", "FEE_STD"}),
    ("ORD-1006", dict(placed_on=NOV(25), delivered_on=DEC(8), total_paise=600_000),
     "refund", 540_000, {"WINDOW_STD", "FEE_ADDENDUM"}, {"FEE_STD"}),
    ("ORD-1007", dict(placed_on=NOV(5), delivered_on=NOV(25), total_paise=1_000_000, region="remote"),
     "refund", 850_000, {"REGION_REMOTE", "FEE_STD"}, {"WINDOW_STD"}),
    ("ORD-1008", dict(placed_on=NOV(10), delivered_on=NOV(20)), "deny", None, {"WINDOW_STD"}, set()),
    ("ORD-1009", dict(order_on_hold=True), "escalate", None, {"FRAUD_HOLD"}, set()),
    ("ORD-1010", dict(total_paise=7_200_000), "escalate", None, {"LIMIT"}, set()),
    ("ORD-1011", dict(live_refund="succeeded"), "deny", None, {"ONE_REFUND"}, set()),
    ("ORD-5030", dict(), "refund", 499_900, {"WINDOW_STD", "FEE_STD"}, set()),
    ("ORD-5040", dict(shipment_status="in_transit", delivered_on=None, total_paise=349_900),
     "refund", 349_900, {"CANCEL"}, set()),
    ("ORD-6001", dict(placed_on=NOV(10), delivered_on=NOV(20)), "deny", None, {"WINDOW_STD"}, set()),
    ("ORD-6002", dict(placed_on=NOV(10), delivered_on=NOV(20)), "deny", None, {"WINDOW_STD"}, set()),
    ("ORD-6003", dict(account_on_hold=True), "escalate", None, {"FRAUD_HOLD"}, set()),
]


@pytest.mark.parametrize("order_id, changes, outcome, amount, winning, overridden", FIXED_ORDERS,
                         ids=[row[0] for row in FIXED_ORDERS])
def test_fixed_orders(order_id, changes, outcome, amount, winning, overridden):
    d = run(facts(order_id=order_id, **changes))
    assert (d.order_id, d.outcome, d.amount_paise) == (order_id, outcome, amount)
    assert ids(d.winning) == winning
    assert ids(d.overridden) == overridden
    if outcome == "refund":
        assert d.amount_paise + d.fee_paise == d.total_paise
        assert d.action and d.steps
    else:
        assert (d.action, d.fee_percent, d.fee_paise, d.steps) == (None, None, None, [])


@pytest.mark.parametrize("days, percent", [(0, 0), (14, 0), (15, 15), (30, 15)])
def test_fee_starts_on_day_15(days, percent):
    assert run(on_day(days)).fee_percent == percent


@pytest.mark.parametrize("last_day, changes", [
    (30, {}),
    (45, dict(region="remote")),
    (90, dict(defect_verified=True)),
    (90, dict(defect_verified=True, region="remote")),  # the longer window wins
])
def test_last_day_of_each_window_is_included(last_day, changes):
    assert run(on_day(last_day, **changes)).outcome == "refund"
    assert run(on_day(last_day + 1, **changes)).outcome == "deny"


@pytest.mark.parametrize("placed_on, percent", [(NOV(14), 15), (NOV(15), 10)])
def test_addendum_goes_by_order_date(placed_on, percent):
    assert run(on_day(20, placed_on=placed_on)).fee_percent == percent


def test_limit_is_exclusive():
    assert run(facts(total_paise=5_000_000)).outcome == "refund"
    assert run(facts(total_paise=5_000_001)).outcome == "escalate"


@pytest.mark.parametrize("total, fee", [
    (3, 0),        # 0.45
    (10, 2),       # 1.5 rounds up
    (30, 5),       # 4.5 rounds up, not to the even number
    (99_999, 15_000),  # 14,999.85
])
def test_fee_rounds_half_up(total, fee):
    d = run(on_day(20, total_paise=total))
    assert (d.fee_paise, d.amount_paise) == (fee, total - fee)


def test_earlier_checks_win():
    """Start with every problem at once, then remove the deciding one each time."""
    changes = dict(live_refund="succeeded", account_on_hold=True, total_paise=7_200_000,
                   shipment_status="lost", placed_on=NOV(1), delivered_on=None)
    for rule_id, fix in [
        ("ONE_REFUND", dict(live_refund=None)),
        ("FRAUD_HOLD", dict(account_on_hold=False)),
        ("LIMIT", dict(total_paise=100_000)),
        ("LOST", dict(shipment_status="processing")),
        ("CANCEL", dict(shipment_status="delivered", delivered_on=NOV(20))),
        ("WINDOW_STD", {}),
    ]:
        assert ids(run(facts(**changes)).winning) == {rule_id}
        changes |= fix


@pytest.mark.parametrize("status", ["pending", "unknown"])
def test_unresolved_refund_is_denied_as_still_being_resolved(status):
    d = run(facts(live_refund=status))
    assert d.outcome == "deny"
    assert "still being resolved" in d.reason


@pytest.mark.parametrize("changes", [
    dict(shipment_status="cancelled"),
    dict(delivered_on=None),
    dict(delivered_on=TODAY + timedelta(days=1)),
])
def test_unexpected_records_escalate(changes):
    d = run(facts(**changes))
    assert (d.outcome, d.amount_paise, d.winning) == ("escalate", None, [])


@pytest.mark.parametrize("status", ["processing", "in_transit"])
def test_undelivered_order_is_cancelled_and_refunded_in_full(status):
    d = run(facts(shipment_status=status, delivered_on=None))
    assert (d.action, d.fee_paise, d.amount_paise) == ("cancel_and_refund", 0, 499_900)
    assert d.steps == ["Cancel the shipment.", "Refund Rs 4,999 to the customer.",
                       "If the refund definitely fails, the shipment is reinstated."]


def test_refund_step_shows_the_fee():
    d = run(on_day(20, total_paise=800_050))
    assert d.steps == ["Refund Rs 6,800.42 to the customer "
                       "(Rs 8,000.50 less a 15% restocking fee of Rs 1,200.08)."]


def test_waiver_is_not_listed_before_a_fee_is_due():
    d = run(on_day(10, tier="enterprise"))
    assert ids(d.winning) == {"WINDOW_STD", "FEE_STD"}
    assert d.overridden == []


def test_remote_enterprise_order_with_a_defect():
    d = run(on_day(20, region="remote", tier="enterprise", defect_verified=True))
    assert [r.rule_id for r in d.winning] == ["DEFECT", "TIER_ENT"]  # DEFECT once, though it decides twice
    assert ids(d.overridden) == {"WINDOW_STD", "REGION_REMOTE", "FEE_STD"}


def test_rule_ids_and_citations():
    assert {i: rule.ref.citation for i, rule in RULES.items()} == {
        "WINDOW_STD": "[Refund Policy 2.1]", "ONE_REFUND": "[Refund Policy 3.1]",
        "FEE_STD": "[Restocking Fees 2.1]", "FEE_ADDENDUM": "[Addendum 2026-11 1.1]",
        "DEFECT": "[Warranty and Defects 2.1]", "TIER_ENT": "[Account Tier Rules 2.1]",
        "REGION_REMOTE": "[Regional Exceptions 2.1]", "CANCEL": "[Cancellations 2.1]",
        "LOST": "[Shipping and SLA 3.1]", "FRAUD_HOLD": "[Fraud Escalation 2.1]",
        "LIMIT": "[Approvals and Limits 2.1]"}
    assert all(i == rule.ref.rule_id for i, rule in RULES.items())
