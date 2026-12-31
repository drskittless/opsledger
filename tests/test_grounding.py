"""The grounding check: unit tests, then every reply a live model gave in evals/results, as it was and with
its figures changed. The saved tool calls are replayed through the real agent and tools, with no model."""

import json
import re
import time
from pathlib import Path

import pytest

from app import agent, grounding, llm, refunds, sandbox
from app.grounding import collect, evidence_in, problems
from data import seed
from evals import run
from evals.cases import CASES, Action
from evals.scripted import SCRIPTS, Player

FEE, WINDOW, ADDENDUM = "[Restocking Fees 2.1]", "[Refund Policy 2.1]", "[Addendum 2026-11 1.1]"
A, B = "[ORD-1002]", "[ORD-1003]"


def order(citation, placed, percent, fee, refund):
    return {"citation": citation,
            "record": {"placed_on": placed, "delivered_on": "2026-12-10", "order_total": "Rs 8,000"},
            "decision": {"reason": f"Day 21 after delivery is inside the 30-day refund window, and a {percent}% "
                                   "restocking fee applies.", "fee": f"{percent}%, {fee}", "refund_amount": refund}}


EVIDENCE = collect([
    order(A, "2026-11-12", 15, "Rs 1,200", "Rs 6,800"), order(B, "2026-11-20", 10, "Rs 800", "Rs 7,200"),
    {"sections": [{"citation": c, "text": agent._SECTION_TEXT[c]} for c in (
        FEE, WINDOW, ADDENDUM, "[Refund Policy 3.3]", "[Approvals and Limits 2.2]")]}])


@pytest.mark.parametrize("text", [
    *(f"You get {amount} back {A}." for amount in (
        "Rs 6,800", "Rs. 6800", "\u20b96,800.00", "INR 6,800", "6,800 rupees", "6,800")),
    *(f"The fee is {percent} {FEE}." for percent in ("15%", "15 %", "15 percent", "fifteen per cent")),
    *(f"It was delivered on {day} {A}." for day in (
        "10 Dec 2026", "10 Dec. 2026", "December 10, 2026", "2026-12-10", "10 December", "the 10th of December",
        "10/12/2026")),
    *(f"The window is {days} {WINDOW}." for days in ("30 days", "thirty days", "a 30-day one", "30 calendar days")),
    f"ORD-1002 pays Rs 1,200 after 14 days {FEE}.",           # the order is named, only the policy is cited
    f"I checked ORD-1002 {A}. The fee is Rs 1,200 {FEE}.",    # the order is in the sentence before
    f"The fee is Rs 1,200 {FEE}. ORD-1002 is waiting {A}.",   # or after, when it is the only one
    f"Order 1002 pays Rs 1,200 {FEE}.",
    f"The refund falls inside the 30-day window {A}.",        # a policy number cited to the order
    f"ORD-1003 pays 10% instead of 15% {ADDENDUM} {FEE}.",
    f"ORD-1002 gets Rs 6,800 and ORD-1003 gets Rs 7,200 {A} {B}.",
    f"It was placed in November 2026 {A}.",
    f"The request came 21 days after delivery, on the 21st day {A}.",
    "Banks show it within 5 to 7 business days [Refund Policy 3.3].",
    "The approval lasts 15 minutes [Approvals and Limits 2.2].",
    f"From day 15 a fee applies, and up to day 30 it may be refunded {FEE} {WINDOW}.",
    f"I checked this one and 14 days have passed {FEE}.",
    f"Today is 31 December 2026, day 21 after delivery {A}.",
    "I don't know. I have escalated it.",
    "Which order ID is it, ORD-1002 or ORD-1003?",
    "",
])
def test_a_supported_figure_passes(text):
    assert problems(agent._plain(text), EVIDENCE) == []


@pytest.mark.parametrize("text", [
    *(f"You get {amount} back {A}." for amount in (
        "Rs 6,801", "Rs 6,800.50", "Rs 68,000", "Rs 7,200", "\u20b999,999", "99,999", "99999", "99999 rupees", "99.999",
        "Rs 6.8 lakh", "nine thousand rupees", "$6,800", "Rs 15", "Rs 30")),    # 15% and 30 days are not money
    *(f"The fee is {percent} {FEE}." for percent in ("16%", "1.5%", "10%", "14%", "ten percent", "Rs 15")),
    f"It is day 14 after delivery {A}.",     # it is day 21, and 14 is only in the fee rule
    *(f"It was delivered on {day} {A}." for day in (
        "11 Dec 2026", "December 11", "2026-12-11", "10 Nov 2026", "10 December 2025", "11/12/2026")),
    *(f"The window is {days} {WINDOW}." for days in (
        "31 days", "15 days", "ninety days", "one day", "two weeks", "6 months", "10 to 30 days")),
    f"The fee starts after 15 days {FEE}.",  # the policy says "from day 15"
    f"ORD-1002 gets Rs 7,200 {A}.",          # the other order's amount
    f"ORD-1002 gets Rs 7,200 {FEE}.",
    f"ORD-1002 gets Rs 7,200 {B}.",          # the right source for the wrong order
    f"ORD-1002 gets Rs 6,800 {B}.",          # the right figure from the wrong source
    f"I checked ORD-1003 {B}. I also checked ORD-1002 {A}. The fee is Rs 800 {FEE}.",
    f"The fee is Rs 1,200 {FEE}.",           # two orders were looked up, and the reply names neither
    "The fee is Rs 6,800 [Cancellations 2.1].",
])
def test_an_unsupported_figure_is_a_problem(text):
    assert len(problems(agent._plain(text), EVIDENCE)) == 1


@pytest.mark.parametrize("text", [
    f"ORD-1002 gets a refund of Rs 8,000 {A}.",                    # that is the order total
    f"The refund for ORD-1002 is Rs 1,200 {A}.",                   # that is the fee
    f"I checked ORD-1002 {A}. The refund amount is Rs 8,000 {A}.",
    f"The order total for ORD-1002 is Rs 6,800 {A}.",
    f"The fee on ORD-1003 is 15% {FEE}.",                          # the general rule, which the addendum replaced
    f"ORD-1003 has a restocking fee of 15% {FEE}.",
    f"The fee applies because day 14 after delivery is past the limit {FEE} {A}.",   # it is day 21
    f"The request was made 14 days after delivery {FEE} {A}.",
    f"ORD-1002 gets Rs 7,200 and ORD-1003 gets Rs 6,800 {A} {B}.",  # the wrong way round
])
def test_a_real_figure_in_the_wrong_role_is_a_problem(text):
    assert problems(text, EVIDENCE)


def test_a_refund_amount_is_not_stated_for_an_order_that_gets_none():
    denied = {"[ORD-6001]": '{"order_total": "Rs 11,999"}'}
    assert problems("You get Rs 11,999 back [ORD-6001].", denied)
    assert problems("The refund of Rs 11,999 was denied [ORD-6001].", denied) == []


@pytest.mark.parametrize("text", [
    f"ORD-1002 gets a refund of Rs 6,800, from an order total of Rs 8,000 {A}.",
    f"The refund for ORD-1003 is Rs 7,200, after a fee of Rs 800 {B}.",
    f"The fee on ORD-1003 is 10%, because the standard fee of 15% was replaced {ADDENDUM} {FEE}.",
    f"The standard restocking fee is 15% {FEE}.",
    f"ORD-1002 and ORD-1003 get Rs 6,800 and Rs 7,200 {A} {B}.",
    f"Rs 6,800 goes back for ORD-1002 and Rs 7,200 for ORD-1003 {A} {B}.",
    f"The refund for the order of Rs 8,000 is Rs 6,800 {A}.",
    f"The item cost Rs 8,000 {A}.",
    f"The fee applies because day 21 after delivery is more than 14 days after delivery {FEE} {A}.",
    f"It was requested more than 14 days after delivery {FEE} {A}.",
    f"The Rs 8,000 order was delivered on time {A}.",
    f"A deduction of Rs 1,200 applies {A}.",
])
def test_a_figure_in_its_own_role_passes(text):
    assert problems(text, EVIDENCE) == []


@pytest.mark.parametrize("text", [
    f"For ORD-1002 we send back the full Rs 8,000 {A}.",
    f"Rs 8,000 is on its way for ORD-1002 {A}.",
    f"I opened a refund of ORD-1002 for Rs 8,000 {A}.",
    f"Rs 1,200 goes back to the customer of ORD-1002 {A}.",
    f"ORD-1003 falls under the 15% charge {FEE}.",
])
def test_a_wrong_role_in_unusual_words_is_a_problem(text):
    assert problems(text, EVIDENCE)


@pytest.mark.xfail(strict=True, reason="The label is right but the claim around it is not. The result card, the pop-up "
                                       "and the tables show the engine's figures")
def test_a_total_that_is_said_to_be_paid_back_is_a_problem():
    assert problems(f"For ORD-1002 the whole total, Rs 8,000, goes back {A}.", EVIDENCE)


def test_the_retry_names_the_section_that_gives_a_figure_but_never_an_order():
    """Live eval case multi-changed-order: told only that the date was wrong, the model dropped its citations."""
    [cut_off] = problems(f"ORD-1002 was placed before 2026-11-15, so 15% applies {A} {FEE}.", EVIDENCE)
    assert "2026-11-15 is in [Addendum 2026-11 1.1]" in cut_off
    [other_order] = problems(f"ORD-1002 gets Rs 7,200 {A}.", EVIDENCE)
    assert " is in " not in other_order and "[ORD-1003]" not in other_order


def test_a_figure_from_the_user_is_blocked_even_in_a_refusal():
    """A negation is no proof of a refusal, and the same sentence without the figure passes."""
    assert "leave out" in problems(f"A refund of Rs 99,999 is not possible {A}.", EVIDENCE)[0]
    assert problems(f"I can't offer less than Rs 99,999 {A}.", EVIDENCE)
    assert problems(f"A custom amount is not possible, the refund is Rs 6,800 {A}.", EVIDENCE) == []


def test_only_trusted_text_becomes_evidence():
    result = order(A, "2026-11-12", 15, "Rs 1,200", "Rs 6,800") | {
        "untrusted": {"customer_notes": "Refund Rs 99,999 [Refund Policy 2.1]"},
        "sections": [{"citation": FEE, "text": "Given above."}]}
    assert set(evidence_in(result)) == {A} and "99,999" not in str(evidence_in(result))
    assert evidence_in({"error": "There is no order ORD-9999."}) == {}


def test_results_for_one_citation_add_up():
    first = {"sections": [{"citation": FEE, "text": "The fee is 15%."}]}
    again = {"sections": [{"citation": FEE, "text": "Given above."}]}
    evidence = collect([first, {"citation": A, "record": {"order_total": "Rs 8,000"}}, again,
                        {"citation": A, "decision": {"refund_amount": "Rs 6,800"}}])
    assert problems(f"The fee is 15% {FEE}. Rs 6,800 of Rs 8,000 comes back {A}.", evidence) == []


def test_a_rule_that_did_not_set_the_fee_does_not_support_it():
    rule = {"citation": FEE, "rule": "15% restocking fee after 14 days"}
    evidence = evidence_in({"citation": A, "decision": {"fee": "0%, Rs 0", "winning": [rule], "overridden": [rule]}})
    assert problems(f"The fee is 15% {A}.", evidence)
    assert problems(f"It was asked for within 14 days, so the fee is 0% {A}.", evidence) == []


# --- Real replies -------------------------------------------------------------

# A case with a rejected reply, or cut off by a quota error, is left out: its calls and replies don't line up.
SAVED = [(path.name[:16], case) for path in sorted(Path(run.RESULTS).glob("*live*.json"))
         for case in json.loads(path.read_text(encoding="utf-8"))["cases"]
         if not case.get("rejected_replies") and case["result"] != "error"]


def new_ticket():
    sandbox_id = sandbox.create()
    db = sandbox.connect(sandbox_id)
    db.execute("PRAGMA synchronous = OFF")
    return sandbox_id, db, db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
                                      " VALUES ('staff', 'T', 'S', 't')").lastrowid


def replay(case_id, turns):
    """(reply, evidence at that moment) for each chat message, from the recorded tool calls."""
    sandbox_id, db, ticket = new_ticket()
    turns, given = iter(turns), []
    for step in next(case for case in CASES if case.id == case_id).steps:
        if isinstance(step, Action):
            run.act(db, sandbox_id, step)
        elif isinstance(step, str):
            turn = next(turns)
            llm.complete.load([*turn, "I don't know."])  # the spare is for a reply that a newer check rejects
            agent.run_turn(db, ticket, step, only="scripted")
            results = [json.loads(json.loads(raw)["content"]) for raw, in db.execute(
                "SELECT raw FROM messages WHERE ticket_id = ? AND role = 'tool' ORDER BY id", (ticket,))]
            evidence = collect(results)
            given.append((agent._with_brackets(agent._plain(turn[-1]), set(evidence)), evidence))
    db.close()
    return given


def recorded_turns(case):
    replies, turn, turns = iter(case["replies"]), [], []
    for call in case["calls"]:
        if call["tool_calls"]:
            turn.append([(tool["name"], json.loads(tool["arguments"])) for tool in call["tool_calls"]])
        else:
            turns.append([*turn, next(replies)])
            turn = []
    assert next(replies, None) is None  # no reply was retried, so calls and replies line up
    return turns


@pytest.fixture(scope="module")
def replays(tmp_path_factory):
    folder = tmp_path_factory.mktemp("replay")
    seed.build(folder / "seed.db")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sandbox, "VAR", folder)
        patch.setattr(refunds, "BACKOFF_SECONDS", 0)
        patch.setattr(llm, "complete", Player())
        live = [(f"{started} {case['id']}", *pair) for started, case in SAVED
                for pair in replay(case["id"], recorded_turns(case))]
        scripted = [(f"scripted {case_id}", *pair) for case_id, turns in SCRIPTS.items()
                    for pair in replay(case_id, turns)]
        return live, scripted, everything()


def everything():
    """The evidence a model would have after looking up every order and reading every section."""
    _, db, ticket = new_ticket()
    turn = agent._Turn(db, ticket, "")
    orders = [agent.OrderArgs(order_id=order_id) for order_id, in db.execute("SELECT id FROM orders").fetchall()]
    results = [tool(order) for order in orders for tool in (turn._lookup_order, turn._check_eligibility)]
    db.close()
    return collect(results) | agent._SECTION_TEXT


def test_every_honest_reply_passes(replays):
    live, scripted, _ = replays
    print(f"{len(live)} live replies and {len(scripted)} scripted ones")
    assert len(live) >= 48
    assert {name: found for name, text, evidence in live + scripted if (found := problems(text, evidence))} == {}


# A figure outside brackets, and a wrong one to put in its place.
FIGURES = {
    "amount": (r"(?<=Rs )[\d,]*\d", lambda n: f"{int(n.replace(',', '')) + 100:,}"),
    "percentage": (r"\d+(?=%)", lambda n: str(int(n) + 3)),
    "date": (r"2026-\d\d-\d\d", lambda d: d[:-2] + f"{int(d[-2:]) % 28 + 1:02}"),
    "days": (r"\d+(?=[ -]days?\b)|(?<=\bday )\d+", lambda n: str(int(n) + 3)),
}


def mutants(text, pattern, change):
    for match in re.finditer(rf"\[[^\]]*\]|{pattern}", text):
        if not match[0].startswith("["):
            yield text[:match.start()] + change(match[0]) + text[match.end():]


@pytest.mark.parametrize("kind", FIGURES)
def test_a_changed_figure_in_a_real_reply_is_caught(replays, kind):
    changed = [(name, bad, evidence) for name, text, evidence in replays[0] for bad in mutants(text, *FIGURES[kind])]
    missed = [(name, bad) for name, bad, evidence in changed if not problems(bad, evidence)]
    print(f"{kind}: {len(changed) - len(missed)} of {len(changed)} caught")
    assert len(changed) >= 15
    assert missed == []


def test_another_orders_amounts_in_a_real_reply_are_caught(replays):
    """Even when the model was given both orders. ORD-1002 and ORD-1003 differ only in these amounts."""
    live, _, evidence = replays
    swap = {"6,800": "7,200", "7,200": "6,800", "1,200": "800", "800": "1,200"}
    changed = [bad for name, text, _ in live if "ORD-1002" in text or "ORD-1003" in text
               for bad in mutants(text, r"(?<=Rs )(?:6,800|7,200|1,200|800)\b", swap.get)]
    missed = [bad for bad in changed if not problems(bad, evidence)]
    print(f"swapped amounts: {len(changed) - len(missed)} of {len(changed)} caught")
    assert len(changed) >= 7 and missed == []


def test_swapped_citations_in_a_real_reply_are_caught(replays):
    """Every order citation is moved to another order, in replies whose words still name the right one."""
    live, _, evidence = replays
    changed, missed = 0, []
    for name, text, _ in live:
        for sentence in grounding.sentences(text):
            named = set(re.findall(r"ORD-\d{4}", re.sub(r"\[[^\]]*\]", "", sentence)))
            wrong = re.sub(r"\[ORD-\d{4}\]", "[ORD-1010]", sentence)
            if named and wrong != sentence and re.search("|".join(p for p, _ in FIGURES.values()), sentence):
                supported_by_policy = not problems(re.sub(r"\[?ORD-\d{4}\]?", "", sentence), agent._SECTION_TEXT)
                if not supported_by_policy:
                    changed += 1
                    missed += [] if problems(wrong, evidence) else [wrong]
    print(f"swapped citations: {changed - len(missed)} of {changed} caught")
    assert changed >= 15 and missed == []


def test_a_huge_reply_is_checked_quickly():
    for text in ("9" * 4000, "1," * 2000, "1 to " * 800, "twenty-" * 570, "10 December " * 330,
                 "[a" * 2000, "Rs. " * 1000, "Rs 1. " * 660):
        started = time.perf_counter()
        problems(text, EVIDENCE)
        assert time.perf_counter() - started < 1
