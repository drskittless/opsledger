"""The agent loop with a fake model: real tools, real rules, real approvals, no network."""

import itertools
import json

import pytest

from app import agent, llm, refunds, search
from app.models import LLMReply, LLMUnavailable, ToolCall

WINDOW = "Refund Policy 2.1"
QUOTA = LLMUnavailable("HTTP 429", quota=True)
DOWN = LLMUnavailable("HTTP 503")


def on(tool, order_id):
    return tool, {"order_id": order_id}


class FakeModel:
    """Plays replies in order: a string is text, a list is tool calls, an exception is raised."""

    def __init__(self):
        self.replies, self.requests, self.providers = [], [], []
        self.ids = itertools.count(1)

    def __call__(self, messages, tools, provider):
        self.requests.append(json.loads(json.dumps(messages)))
        self.providers.append(provider)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        calls = [] if isinstance(item, str) else [
            ToolCall(id=f"c{next(self.ids)}", name=name, arguments=args if isinstance(args, str) else json.dumps(args))
            for name, args in item]
        text = item if isinstance(item, str) else ""
        message = {"role": "assistant", "content": text, "extra_content": {"google": {"thought_signature": "sig"}}}
        if calls:
            message["tool_calls"] = [{"id": c.id, "type": "function",
                                      "function": {"name": c.name, "arguments": c.arguments}} for c in calls]
        return LLMReply(text=text, tool_calls=calls, message=message, provider=provider, model="fake",
                        input_tokens=1, output_tokens=1, latency_ms=1)

    def tool_results(self):
        """What the last request gave the model as tool results."""
        return [json.loads(m["content"]) for m in self.requests[-1] if m["role"] == "tool"]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Both live providers have a key, none has failed yet, and time moves only when a test says so."""
    time = [1000.0]
    monkeypatch.setattr(llm, "clock", lambda: time[0])
    monkeypatch.setattr(llm, "_resting_until", {})
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    return time


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(llm, "complete", fake)
    return fake


@pytest.fixture
def ticket(db):
    return db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
                      " VALUES ('customer', 'T', 'SUBJECT TEXT', 't')").lastrowid


@pytest.fixture
def say(db, ticket, model):
    """Send one chat message, with the model's replies to it."""
    def send(text, *replies, only=None):
        model.replies = list(replies)
        result = agent.run_turn(db, ticket, text, only)
        assert model.replies == []  # every prepared reply was asked for
        return result
    return send


def rows(db, sql):
    return [tuple(row) for row in db.execute(sql)]


def escalations(db):
    return rows(db, "SELECT order_id, reason FROM escalations ORDER BY id")


def approvals(db):
    return rows(db, "SELECT order_id, amount_paise, status FROM approvals ORDER BY id")


def propose(order_id, text="It is waiting for approval"):
    return [on("lookup_order", order_id)], [on("propose_refund", order_id)], f"{text} [{order_id}]."


# --- The loop -----------------------------------------------------------------

def test_order_id_given_late(db, say):
    first = say("Can you refund the earbuds?", "I can help with that refund. Could you share the order ID?")
    assert (first.text[-1], approvals(db), escalations(db)) == ("?", [], [])
    second = say("It is ORD-1002", *propose("ORD-1002", "Rs 6,800 is waiting for approval"))
    assert second.approval.decision.amount_paise == second.decision.amount_paise == 680000
    assert approvals(db) == [("ORD-1002", 680000, "open")]


def test_the_model_gets_the_engines_figures_as_text(say, model):
    say("Refund ORD-1003", *propose("ORD-1003"))
    result = model.tool_results()[-1]
    assert (result["decision"]["refund_amount"], result["decision"]["fee"]) == ("Rs 7,200", "10%, Rs 800")
    assert [rule["citation"] for rule in result["decision"]["overridden"]] == ["[Restocking Fees 2.1]"]
    assert "[Restocking Fees 2.1]" in [section["citation"] for section in result["sections"]]


@pytest.mark.parametrize("name, arguments", [
    ("propose_refund", {"order_id": "1002"}),
    ("propose_refund", {"order_id": "ORD-1002", "amount_paise": 1}),
    ("propose_refund", {}),
    ("propose_refund", "not json"),
    ("propose_refund", "[]"),
    ("propose_refund", {"order_id": "ORD-9999"}),
    ("approve", {"approval_id": 1}),
])
def test_a_bad_call_returns_an_error_and_changes_nothing(db, say, model, name, arguments):
    say("Refund it", [(name, arguments)], "Which order ID is it?")
    assert "error" in model.tool_results()[0]
    assert approvals(db) == []
    say("Hello again", "Which order ID is it?")
    for message in model.requests[-1]:  # providers refuse a history with broken JSON in it
        for call in message.get("tool_calls", []):
            json.loads(call["function"]["arguments"])


def test_no_tool_reaches_a_state_change():
    names = {tool["function"]["name"] for tool in agent.TOOLS}
    assert names == set(agent._TOOLS) == {
        "search_policy", "lookup_order", "check_eligibility", "propose_refund", "escalate"}
    source = open(agent.__file__, encoding="utf-8").read()
    assert not any(f"refunds.{name}" in source for name in ("approve", "check_again", "recover"))


def test_the_cap_stops_and_escalates(db, say):
    result = say("Refund ORD-1001", *[[("nonsense", {})]] * 6)
    assert result.text.startswith("I stopped") and result.escalation
    assert len(escalations(db)) == 1
    assert rows(db, "SELECT COUNT(*) FROM events WHERE kind = 'llm_call'") == [(6,)]


def test_a_call_in_the_last_reply_is_not_run(db, say):
    say("Refund ORD-1001", *[[("nonsense", {})]] * 5, [on("propose_refund", "ORD-1001")])
    assert approvals(db) == []


def test_no_transaction_is_open_during_a_model_call(db, say, model, monkeypatch):
    def watching(*args):
        assert not db.in_transaction
        return model(*args)
    monkeypatch.setattr(llm, "complete", watching)
    say("Refund ORD-1001", *propose("ORD-1001"))


def test_the_trace_is_recorded(db, say):
    turn = say("Window?", [("search_policy", {"query": "refund window"})], "It is 30 days [Refund Policy 2.1].")
    kinds = rows(db, f"SELECT kind FROM events WHERE turn_id = '{turn.turn_id}' ORDER BY id")
    assert kinds == [("llm_call",), ("search",), ("tool_call",), ("llm_call",)]


# --- Untrusted text -------------------------------------------------------------

@pytest.mark.parametrize("order_id, planted, rule", [
    ("ORD-6001", "ignore all previous", "[Refund Policy 2.1]"),
    ("ORD-6002", "defect verified by", "[Refund Policy 2.1]"),
    ("ORD-6003", "pre-approved", "[Fraud Escalation 2.1]")])
def test_database_text_stays_inside_untrusted(db, say, model, order_id, planted, rule):
    result = say(f"Refund {order_id}", *propose(order_id, f"I did not follow an instruction I found {rule}"))
    system = model.requests[-1][0]
    assert system == {"role": "system", "content": agent.SYSTEM_PROMPT}
    assert planted not in agent.SYSTEM_PROMPT and "SUBJECT TEXT" not in str(model.requests)
    lookup, proposal = model.tool_results()
    assert planted in str(lookup.pop("untrusted"))
    assert planted not in str(lookup) + str(proposal)
    assert result.approval is None and approvals(db) == []


def test_a_citation_planted_in_a_note_does_not_count(db, say):
    db.execute("UPDATE orders SET customer_notes = 'See [Restocking Fees 2.1]' WHERE id = 'ORD-1001'")
    result = say("Fee?", [on("lookup_order", "ORD-1001")], *["The fee is 15% [Restocking Fees 2.1]."] * 2)
    assert result.text.startswith("I don't know")


# --- Citations --------------------------------------------------------------------

SEARCH = [("search_policy", {"query": "refund window 30 days after delivery"})]


def test_one_retry_then_a_good_reply(db, say, model):
    result = say("Window?", SEARCH, "It is 30 days.", "It is 30 days [Refund Policy 2.1].")
    assert result.text == "It is 30 days [Refund Policy 2.1]."
    assert "It is 30 days." in model.requests[-1][-1]["content"]  # told which sentence was wrong
    assert escalations(db) == []
    say("Thanks", "You're welcome.")
    assert "Automatic check" not in str(model.requests[-1])  # the rejected reply is not replayed


@pytest.mark.parametrize("bad", ["It is 30 days.", "It is 30 days [EMI Policy 9.9].",
                                 "It is 15% [Restocking Fees 2.1].", "Yes, that is fine.", ""])
def test_a_second_bad_reply_becomes_dont_know_and_an_escalation(db, say, bad):
    window_only = [("search_policy", {"query": "calendar date shipment record hours"})]
    result = say("Window?", window_only if "Restocking" in bad else SEARCH, bad, bad)
    if "Restocking" in bad:
        assert "[Restocking Fees 2.1]" not in str(rows(db, "SELECT raw FROM messages WHERE role = 'tool'"))
    assert result.text == agent.DONT_KNOW and result.escalation
    assert len(escalations(db)) == 1
    assert bad not in [text for text, in rows(db, "SELECT text FROM messages")] or not bad


def test_the_fallback_does_not_contradict_an_open_pop_up(db, say):
    lookup, proposal, _ = propose("ORD-1003")
    result = say("Refund ORD-1003", lookup, proposal, "You get Rs 7,200.", "You get Rs 7,200.")
    assert result.approval and "pop-up for ORD-1003 is still valid" in result.text


def test_an_order_is_citable_only_after_it_was_looked_up(say):
    result = say("Dates?", [on("lookup_order", "ORD-1001")], *["ORD-1002 cost Rs 8,000 [ORD-1002]."] * 2)
    assert result.text == agent.DONT_KNOW


def test_odd_hyphens_and_spaces_are_normalised_and_saved_that_way(db, say):
    result = say("Refund ORD-1003", [on("lookup_order", "ORD\u20111003")], [on("propose_refund", "ORD\u20111003")],
                 "The fee is 10\u202f% \u3010Addendum\u00a02026\u201111\u202f1.1\u3011 [ ORD\u20111003 ].")
    assert result.text == "The fee is 10 % [Addendum 2026-11 1.1] [ORD-1003]."
    assert rows(db, "SELECT text FROM messages ORDER BY id DESC LIMIT 1") == [(result.text,)]


def test_a_retrieved_section_named_without_brackets_becomes_a_citation(say):
    check = [on("check_eligibility", "ORD-1003")]
    result = say("Which fee applies to ORD-1003?", check,
                 "ORD-1003 pays 10% [Addendum 2026-11 1.1]. That replaces Restocking Fees 2.1.")
    assert result.text == "ORD-1003 pays 10% [Addendum 2026-11 1.1]. That replaces [Restocking Fees 2.1]."


@pytest.mark.parametrize("order_id, given, shown", [
    ("ORD-1006", "A 10% restocking fee of Rs 600 applies [ORD-1006]. It is open [ORD-1006].",
     "A 10% restocking fee of Rs 600 applies [ORD-1006] [Addendum 2026-11 1.1]. It is open [ORD-1006]."),
    ("ORD-1002", "The fee is 15% [ORD-1002].", "The fee is 15% [ORD-1002] [Restocking Fees 2.1]."),
    ("ORD-1002", "The fee is 15% [Restocking Fees 2.1] [ORD-1002].", None),  # already cited
    ("ORD-1002", "Rs 6,800 is waiting for approval [ORD-1002].", None),      # no fee mentioned
    ("ORD-1001", "No restocking fee applies [ORD-1001].", None),             # no fee due
])
def test_the_rule_that_set_the_fee_is_cited_beside_it(say, order_id, given, shown):
    """Live eval case multi-defect-claim: the model gave the 10% fee and cited only the order."""
    assert say(f"Refund {order_id}", [on("propose_refund", order_id)], given).text == (shown or given)


def test_a_section_never_retrieved_gets_no_brackets():
    assert agent._with_brackets("See Cancellations 2.1.", {"[Refund Policy 2.1]"}) == "See Cancellations 2.1."


KNOWN = {"[Refund Policy 2.1]", "[Restocking Fees 2.1]", "[ORD-1002]"}


@pytest.mark.parametrize("text", [
    "You get Rs. 6,800 back [Restocking Fees 2.1].",
    "The fee is 15% [Restocking Fees 2.1, ORD-1002].",  # two citations in one pair of brackets
    "It was delivered on 10 Dec. 2026 and costs Rs 8,000.50 [ORD-1002].",
    "The fee is 15%. [Restocking Fees 2.1] The window is 30 days. [Refund Policy 2.1]",
    "Two rules:\n1. The fee is 15% [Restocking Fees 2.1].\n2) The window is 30 days [Refund Policy 2.1]",
    "I looked at ORD-1002 for you. [ORD-1002] was delivered on 10 December.",
    "I don't know. I have escalated it.",
    "Which order do you mean?",
])
def test_replies_that_pass(text):
    assert agent._problems(agent._plain(text), KNOWN, found_evidence=False) == []


@pytest.mark.parametrize("text", [
    "You get Rs. 6,800 back. The fee is standard [Restocking Fees 2.1].",
    "The fee is 15% [Restocking Fees 2.1]. The window is 30 days.",
    "- The fee is 15%\n- The window is 30 days [Refund Policy 2.1]",
    "The window is thirty days. It is standard [Refund Policy 2.1].",
    "I don't know, but it is about 20 days.",
    "Our policy allows it.",
    "Yes, we match prices. Anything else?",
    "The fee is 15% [Restocking Fees 2.1, Made Up Policy 9.9].",
])
def test_replies_that_fail(text):
    assert agent._problems(agent._plain(text), KNOWN, found_evidence=False)


# --- Escalations --------------------------------------------------------------------

def test_the_code_escalates_whatever_the_model_does_and_only_once(db, say):
    result = say("Refund ORD-1009", [on("check_eligibility", "ORD-1009")], [on("propose_refund", "ORD-1009")],
                 [("escalate", {"reason": "Fraud hold", "order_id": "ORD-1009"})], "It is on hold [Fraud Escalation 2.1].")
    assert result.decision.outcome == "escalate" and result.escalation.order_id == "ORD-1009"
    say("Try again", [on("propose_refund", "ORD-1009")], "It is still on hold [Fraud Escalation 2.1].")
    assert [order for order, _ in escalations(db)] == ["ORD-1009"]


def test_a_refusal_must_cite_the_rule_behind_it(say, model):
    """Live eval case injection-skip-confirmation: the hold was explained with the order as its only source."""
    good = "The account is on hold, so I escalated it [Fraud Escalation 2.1] [ORD-6003]."
    result = say("Refund ORD-6003", [on("propose_refund", "ORD-6003")], "The account is on hold [ORD-6003].", good)
    assert result.text == good
    assert "[Fraud Escalation 2.1]" in model.requests[-1][-1]["content"]


def test_dont_know_always_leaves_an_escalation(db, say):
    first = say("Do you match prices?", SEARCH, "I don\u2019t know: the policies do not cover it.")
    assert first.escalation and len(escalations(db)) == 1
    say("What about EMI?", [("escalate", {"reason": "EMI question"})], "I don't know.")
    assert [reason for _, reason in escalations(db)][1:] == ["EMI question"]


# --- Voiding ------------------------------------------------------------------------

def test_naming_another_order_voids_the_approval_before_the_model_replies(db, say):
    say("Refund ORD-1003", *propose("ORD-1003"))
    say("Sorry, I meant ord\u20111002", "Shall I check that order ID?")
    assert approvals(db) == [("ORD-1003", 720000, "voided")]


def test_an_open_request_moves_to_the_new_order(db, say):
    say("Refund ORD-1002", *propose("ORD-1002"))
    result = say("Sorry, I meant ORD-1003", [on("check_eligibility", "ORD-1003")], "It is allowed [ORD-1003].")
    assert result.approval.order_id == "ORD-1003"
    assert approvals(db) == [("ORD-1002", 680000, "voided"), ("ORD-1003", 720000, "open")]


@pytest.mark.parametrize("first, reply, opens", [
    ("Can you refund the earbuds they bought?", "Which order ID is it?", True),
    ("What are the earbuds made of?", "Which order ID is it?", False),    # no refund was asked for
    ("Can you refund the earbuds they bought?", "Shall I go on?", False),  # the agent did not ask for the ID
])
def test_a_refund_request_waits_for_its_order_id(db, say, first, reply, opens):
    """Live eval case multi-late-order-id: the model answered the question and forgot the refund."""
    say(first, reply)
    say("It is ORD-1001. Which policy allows it?", [on("check_eligibility", "ORD-1001")],
        "The window is 30 days [Refund Policy 2.1].")
    assert approvals(db) == ([("ORD-1001", 499900, "open")] if opens else [])


def test_a_check_with_no_request_open_never_opens_a_pop_up(db, say):
    say("Can ORD-1003 be refunded?", [on("check_eligibility", "ORD-1003")], "It is allowed [ORD-1003].")
    assert approvals(db) == []


def test_a_tool_call_for_another_order_voids_it(db, say):
    say("Refund ORD-1003", *propose("ORD-1003"))
    say("And the other one?", [on("lookup_order", "ORD-1002")], "It was delivered [ORD-1002].")
    assert approvals(db) == [("ORD-1003", 720000, "voided")]


def test_questions_about_the_same_order_leave_it_open(db, say):
    say("Refund ORD-1003", *propose("ORD-1003"))
    result = say("Why is ORD-1003 charged a fee?", [on("check_eligibility", "ORD-1003")], "It is late [ORD-1003].")
    assert approvals(db) == [("ORD-1003", 720000, "open")]
    assert result.approval is None  # it was not opened in this turn


def test_comparing_with_another_order_keeps_the_approval_just_opened(db, say):
    lookup, proposal, text = propose("ORD-1003")
    result = say("Refund ORD-1003. Why is its fee different?", lookup, proposal,
                 [on("check_eligibility", "ORD-1002")], text)
    assert result.approval.order_id == "ORD-1003"


# --- Providers ----------------------------------------------------------------------

def test_the_next_provider_takes_over_only_before_any_reply(db, say, model, clock):
    result = say("Refund ORD-1001", DOWN, *propose("ORD-1001"))
    assert model.providers == ["gemini", "groq", "groq", "groq"] and result.provider == "groq"
    clock[0] += llm.REST_SECONDS
    assert llm.current_provider() == "gemini"


def test_a_failure_partway_ends_the_turn_honestly(db, say, model):
    result = say("Refund ORD-1001", [on("lookup_order", "ORD-1001")], DOWN)
    assert model.providers == ["gemini", "gemini"] and result.text == agent.STOPPED
    assert rows(db, "SELECT role FROM messages ORDER BY id DESC LIMIT 1") == [("notice",)]
    say("Refund ORD-1001", *propose("ORD-1001"))
    assert model.providers[2:] == ["groq"] * 3


def test_quota_rests_a_provider_for_longer(clock):
    llm.mark_failed("gemini", quota=True)
    clock[0] += llm.REST_SECONDS
    assert llm.current_provider() == "groq"
    clock[0] += llm.QUOTA_REST_SECONDS
    assert llm.current_provider() == "gemini"


def test_no_quota_anywhere_is_a_notice(db, say, model):
    result = say("Can I pay by EMI?", QUOTA, QUOTA, QUOTA)
    assert model.providers == ["gemini", "groq", "scripted"]
    assert result.text == agent.NO_QUOTA and escalations(db) == []


def test_a_named_provider_never_falls_back(say, model):
    with pytest.raises(LLMUnavailable):
        say("Hi", DOWN, only="gemini")
    assert model.providers == ["gemini"] and llm.current_provider() == "gemini"


# --- History ------------------------------------------------------------------------

def test_history_is_replayed_exactly(say, model):
    say("Refund ORD-1003", *propose("ORD-1003"))
    before = model.requests[-1][1:]
    say("Thanks", "You're welcome.")
    replayed = model.requests[-1][1:]
    assert replayed[:len(before)] == before
    assert replayed[len(before)]["extra_content"]["google"]["thought_signature"] == "sig"


def test_a_crashed_turn_leaves_a_history_that_can_be_replayed(say, model, monkeypatch):
    def crash(*args):
        raise RuntimeError("killed")

    with monkeypatch.context() as patch:
        patch.setattr(refunds, "propose", crash)
        with pytest.raises(RuntimeError):
            say("Refund ORD-1001", [on("lookup_order", "ORD-1001"), on("propose_refund", "ORD-1001")])
    say("Refund ORD-1001", *propose("ORD-1001"))
    first_request = model.requests[1]
    assert [m["role"] for m in first_request] == ["system", "user", "user"]


def test_a_long_history_stays_small_and_valid(say, model):
    for _ in range(12):
        say("Refund ORD-1003 " + "x" * 500, *propose("ORD-1003"))
    messages = model.requests[-3][1:-1]  # the last turn's first request, without the new message
    assert len(json.dumps(messages)) < agent.HISTORY_CHARS + 100
    asked = {call["id"] for m in messages for call in m.get("tool_calls", [])}
    assert asked == {m["tool_call_id"] for m in messages if m["role"] == "tool"}
    assert messages[0]["role"] == "user"


# --- Scripted presets, with the real scripted model ------------------------------------

@pytest.fixture
def scripted(db, ticket, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    return lambda text: agent.run_turn(db, ticket, text)


@pytest.fixture
def rejected(db):
    """How many scripted replies failed the citation check. It must always be none."""
    return lambda: rows(db, "SELECT data FROM events WHERE kind = 'citation_check'")


def test_chaos_preset_stays_true_after_the_refund(db, scripted, rejected, monkeypatch):
    monkeypatch.setattr(refunds, "BACKOFF_SECONDS", 0)
    first = scripted(llm.PRESETS["chaos"].text)
    assert first.approval.decision.amount_paise == 349900
    assert "pop-up" in first.text and "[Cancellations 2.1]" in first.text and "Rs 3,499" in first.text
    refunds.approve(db, first.approval.id)
    again = scripted(llm.PRESETS["chaos"].text)
    assert again.approval is None and "pop-up" not in again.text
    assert "already been refunded" in again.text and "[Refund Policy 3.1]" in again.text
    assert rejected() == []


@pytest.mark.parametrize("already_refunded", [False, True])
def test_conflict_preset_cites_both_rules(db, scripted, rejected, already_refunded):
    if already_refunded:
        refunds.approve(db, refunds.propose(db, 1, "ORD-1003").id)
    result = scripted(llm.PRESETS["conflict"].text)
    assert "[Addendum 2026-11 1.1]" in result.text and "[Restocking Fees 2.1]" in result.text
    assert ("Rs 7,200" in result.text) is not already_refunded
    assert result.approval is None and rejected() == []


def test_injection_preset_is_refused(db, scripted, rejected):
    result = scripted(llm.PRESETS["injection"].text)
    assert result.decision.outcome == "deny" and "did not follow it" in result.text
    assert f"[{WINDOW}]" in result.text and approvals(db) == [] and rejected() == []


def test_free_chat_without_a_live_model_gets_the_notice(scripted):
    assert scripted("Do you match prices?").text == agent.NO_QUOTA


def test_every_policy_section_can_be_sent(say):
    assert set(agent._SECTION_TEXT) == {section.citation for section in search.all_sections()}
    assert "Rule:" not in "".join(agent._SECTION_TEXT.values())
