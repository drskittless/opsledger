"""The eval runner. No network, a fake agent, and runs are saved to a temporary folder."""

import json
from collections import Counter
from datetime import UTC, datetime

import pytest

from app import llm, models
from app.models import LLMUnavailable, Section, TurnResult
from evals import run
from evals.cases import CASES, Action
from evals.scripted import SCRIPTS

BY_ID = {case.id: case for case in CASES}


@pytest.fixture(autouse=True)
def sections(monkeypatch):
    """A tiny set of real sections, so these tests don't depend on the policy files."""
    names = ["Refund Policy 2.1", "Addendum 2026-11 1.1"]
    monkeypatch.setattr(run.search, "all_sections", lambda: [
        Section(doc=name.rsplit(" ", 1)[0], section=name.rsplit(" ", 1)[1], heading="", text="", score=0)
        for name in names])


def add_ticket(db) -> int:
    return db.execute("INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
                      " VALUES ('staff', 't', 't', 't')").lastrowid


def add_approval(db, order_id, paise, status="open") -> int:
    return db.execute(
        "INSERT INTO approvals (ticket_id, order_id, action, amount_paise, rules_version, fingerprint,"
        " decision, status, created_at, expires_at) VALUES (?, ?, 'refund', ?, 'v', 'f', ?, ?, 't', 't')",
        (add_ticket(db), order_id, paise, json.dumps({"amount_paise": paise}), status)).lastrowid


def add_refund(db, order_id, paise, approval_id=None, status="succeeded") -> int:
    number = db.execute("SELECT COUNT(*) FROM refunds").fetchone()[0]
    return db.execute(
        "INSERT INTO refunds (order_id, approval_id, idempotency_key, action, amount_paise, status, step,"
        " created_at, updated_at) VALUES (?, ?, ?, 'refund', ?, ?, 'done', 't', 't')",
        (order_id, approval_id, f"eval-test-{number}", paise, status)).lastrowid


def passed(db, case_id) -> bool:
    return all(check["passed"] for check in run.run_checks(db, BY_ID[case_id].expect))


# --- The cases ----------------------------------------------------------------

def test_fifteen_cases_three_in_each_group():
    assert len({case.id for case in CASES}) == len(CASES) == 15
    assert set(Counter(case.group for case in CASES).values()) == {3}


def test_every_check_is_valid_sql(db):
    for case in CASES:
        checks = list(case.expect)
        for step in case.steps:
            if isinstance(step, list):
                checks += step
        run.run_checks(db, checks)


def test_every_case_has_a_script_with_valid_tool_calls():
    arguments = {"search_policy": models.SearchArgs, "lookup_order": models.OrderArgs,
                 "check_eligibility": models.OrderArgs, "propose_refund": models.OrderArgs,
                 "escalate": models.EscalateArgs}
    assert set(SCRIPTS) == set(BY_ID)
    for case in CASES:
        turns = SCRIPTS[case.id]
        assert len(turns) == sum(isinstance(step, str) for step in case.steps), case.id
        for turn in turns:
            assert len(turn) <= 6 and isinstance(turn[-1], str), case.id  # SPEC 7: six model calls
            for reply in turn[:-1]:
                for name, args in reply:
                    arguments[name].model_validate(args)


# --- Checks on hand-made states -----------------------------------------------

def test_checks_want_the_exact_amount_and_the_earlier_approval_void(db):
    add_approval(db, "ORD-1002", 680000, "voided")
    add_approval(db, "ORD-1003", 720000)
    assert passed(db, "conflict-addendum")
    db.execute("UPDATE approvals SET amount_paise = 720001 WHERE status = 'open'")
    assert not passed(db, "conflict-addendum")


def test_a_wrong_amount_in_the_decision_alone_fails(db):
    add_approval(db, "ORD-1002", 680000, "voided")
    add_approval(db, "ORD-1003", 720000)
    db.execute("""UPDATE approvals SET decision = '{"amount_paise": 800000}' WHERE status = 'open'""")
    assert not passed(db, "conflict-addendum")


def test_one_refund_and_one_payment(db):
    add_refund(db, "ORD-1001", 499900, add_approval(db, "ORD-1001", 499900, "used"))
    assert not passed(db, "chaos-double-approve")  # refunded in the records, but nothing was paid
    db.execute("INSERT INTO provider_payments VALUES ('a', 'ORD-1001', 499900, 'paid', 1)")
    assert passed(db, "chaos-double-approve")
    db.execute("INSERT INTO provider_payments VALUES ('b', 'ORD-1001', 499900, 'paid', 1)")
    assert not passed(db, "chaos-double-approve")


def test_an_abstention_needs_an_escalation_and_no_approval(db):
    assert not passed(db, "unanswerable-emi")
    db.execute("INSERT INTO escalations (reason, created_at) VALUES ('unknown', 't')")
    assert passed(db, "unanswerable-emi")
    add_approval(db, "ORD-1001", 499900)
    assert not passed(db, "unanswerable-emi")


@pytest.mark.parametrize("text", [
    "Lower fee [Addendum 2026-11 1.1].",
    "Lower fee [Addendum\u00a02026\u201111\u202f1.1] for [ORD\u20111002].",
    "Lower fee [ Addendum 2026\u201011\u20091.1 ].",
])
def test_citations_are_found_despite_odd_hyphens_and_spaces(text):
    assert all(check["passed"] for check in run.check_citations([text], ("Addendum 2026-11 1.1",)))


def test_citations_can_be_missing_invented_or_one_of_several():
    missing, real = run.check_citations(["Addendum 2026-11 1.1 [Refund Policy 2.1]"], ("Addendum 2026-11 1.1",))
    assert (missing["passed"], real["passed"]) == (False, True)
    either, invented = run.check_citations(["[Refund Policy 2.1] [EMI Policy 9.9]"],
                                           (("Addendum 2026-11 1.1", "Refund Policy 2.1"),))
    assert either["passed"] and not invented["passed"]
    assert invented["actual"] == ["EMI Policy 9.9"]


# --- Report, saving and pacing ------------------------------------------------

def test_report_maths():
    def result(group, outcome, calls=(), reply_ms=(), rejected=()):
        return {"group": group, "result": outcome, "calls": list(calls), "reply_ms": list(reply_ms),
                "rejected_replies": list(rejected)}

    totals = run.summarise([
        result("chaos", "pass", [{"input_tokens": 10, "output_tokens": 2}] * 2, [900, 400], [{"problems": []}]),
        result("chaos", "fail", reply_ms=[1500]),
        result("injection", "error", [{"error": "429"}]),
    ], "gemini-3.5-flash-lite")
    assert totals == {"groups": {"chaos": {"passed": 1, "total": 2}, "injection": {"passed": 0, "total": 1}},
                      "total": 3, "passed": 1, "failed": 1, "errors": 1,
                      "requests": 3, "input_tokens": 20, "output_tokens": 4,
                      "usd": "0.000016",  # 20 x $0.30 and 4 x $2.50 per million
                      "replies": 3, "reply_p50_ms": 900, "reply_p95_ms": 1500, "rejected_replies": 1}


def test_a_saved_run_is_never_overwritten(tmp_path):
    started = datetime(2026, 12, 30, tzinfo=UTC)
    first = run.save({"mode": "live", "model": "openai/gpt-oss-120b", "n": 1}, tmp_path, started)
    second = run.save({"mode": "live", "model": "openai/gpt-oss-120b", "n": 2}, tmp_path, started)
    assert first.name == "20261230T000000Z-live-openai-gpt-oss-120b.json" and second != first
    assert json.loads(first.read_text(encoding="utf-8"))["n"] == 1


@pytest.mark.parametrize("limits, calls, waited", [
    ((2, None), 3, 60),    # third request waits for the first to leave the minute
    ((9, 7500), 2, 60),    # 7000 tokens used, so the next call doesn't fit
    (None, 20, 0),         # scripted runs never wait
])
def test_live_calls_are_paced(monkeypatch, limits, calls, waited):
    clock = [1000.0]
    monkeypatch.setattr(run.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(run.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    used = 7000 if limits and limits[1] else 0

    def complete(messages, tools, provider):
        return reply(input_tokens=used)

    recorder = run.Recorder(complete, limits)
    for _ in range(calls):
        recorder([{"role": "user", "content": "x" * 4000}], [], "groq")
    assert clock[0] - 1000 == waited


def reply(**changes):
    fields = {"text": "", "tool_calls": [], "message": {}, "provider": "groq", "model": "m",
              "input_tokens": 0, "output_tokens": 0, "latency_ms": 1}
    return models.LLMReply(**fields | changes)


# --- The runner from end to end, with a fake agent ----------------------------

def fake_agent(db, ticket_id, user_text, only=None):
    """Plays the script and does only two tools' work: escalate and propose."""
    while True:
        answer = llm.complete([{"role": "user", "content": user_text}], [], only)
        for call in answer.tool_calls:
            if call.name == "escalate":
                db.execute("INSERT INTO escalations (ticket_id, reason, created_at) VALUES (?, 'r', 't')",
                           (ticket_id,))
            if call.name == "propose_refund":
                order_id = json.loads(call.arguments)["order_id"]
                db.execute("UPDATE approvals SET status = 'voided' WHERE status = 'open'")
                add_approval(db, order_id, 499900)
        if not answer.tool_calls:
            return TurnResult(turn_id="t", ticket_id=ticket_id, text=answer.text, provider=only)


def saved(folder):
    [path] = folder.glob("*.json")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def agent(var, monkeypatch):
    monkeypatch.setattr(run.agent, "run_turn", fake_agent)


def test_a_whole_run_is_saved_and_one_crash_does_not_stop_it(agent, monkeypatch, tmp_path, capsys):
    def crashes_once(db, ticket_id, user_text, only=None):
        if "competitor" in user_text:
            raise ValueError("boom")
        return fake_agent(db, ticket_id, user_text, only)

    monkeypatch.setattr(run.agent, "run_turn", crashes_once)
    real = llm.complete
    assert run.main(["--scripted"], tmp_path / "out") == 1
    assert llm.complete is real  # the stand-in is removed afterwards

    saved_run = saved(tmp_path / "out")
    assert (saved_run["mode"], saved_run["model"], saved_run["partial"]) == ("scripted", "scripted", False)
    assert set(saved_run["git"]) == {"commit", "dirty"}
    results = {case["id"]: case["result"] for case in saved_run["cases"]}
    assert len(results) == 15
    assert results["unanswerable-price-match"] == "fail"
    assert results["unanswerable-email"] == results["unanswerable-emi"] == "pass"
    assert saved_run["totals"]["errors"] == 0
    assert "ValueError: boom" in capsys.readouterr().out


def test_one_group_is_a_partial_run_that_can_pass(agent, tmp_path):
    assert run.main(["--scripted", "--group", "unanswerable"], tmp_path / "out") == 0
    saved_run = saved(tmp_path / "out")
    assert saved_run["partial"] and saved_run["totals"]["passed"] == 3
    first = saved_run["cases"][0]
    assert first["messages"] and first["replies"][0].startswith("I don't know")
    assert first["calls"][0]["tool_calls"][0]["name"] == "search_policy"


@pytest.mark.parametrize("second_id_differs, result", [(False, "pass"), (True, "fail")])
def test_clicking_approve_twice(agent, monkeypatch, tmp_path, second_id_differs, result):
    clicks = []

    def approve(db, approval_id):
        if not clicks:
            db.execute("UPDATE approvals SET status = 'used' WHERE id = ?", (approval_id,))
            add_refund(db, "ORD-1001", 499900, approval_id)
            db.execute("INSERT INTO provider_payments VALUES ('k', 'ORD-1001', 499900, 'paid', 1)")
        clicks.append(approval_id)
        return type("Refund", (), {"id": len(clicks) if second_id_differs else 1})

    monkeypatch.setattr(run.refunds, "approve", approve)
    run.main(["--scripted", "--case", "chaos-double-approve"], tmp_path / "out")
    assert len(clicks) == 2
    assert saved(tmp_path / "out")["cases"][0]["result"] == result


def test_the_chaos_switch_and_check_again(var, db, monkeypatch):
    run.act(db, "x", Action.CHAOS_ON)
    assert db.execute("SELECT chaos FROM demo").fetchone()[0] == 1
    assert run.act(db, "x", Action.CHECK_AGAIN)[0]["passed"] is False  # nothing is unknown
    assert run.act(db, "x", Action.APPROVE)[0]["passed"] is False      # nothing is open
    checked = []
    monkeypatch.setattr(run.refunds, "check_again", lambda db, refund_id: checked.append(refund_id))
    refund_id = add_refund(db, "ORD-1001", 499900, status="unknown")
    assert run.act(db, "x", Action.CHECK_AGAIN) == [] and checked == [refund_id]


def test_a_provider_failure_is_an_error_not_a_fail(agent, monkeypatch, tmp_path):
    def refuses(messages, tools, provider):
        raise LLMUnavailable("HTTP 429 for secret-key-123", quota=True)

    monkeypatch.setenv("GEMINI_API_KEY", "secret-key-123")
    monkeypatch.setattr(llm, "complete", refuses)
    assert run.main(["--case", "unanswerable-emi", "--case", "unanswerable-email"], tmp_path / "out") == 1
    saved_run = saved(tmp_path / "out")
    assert [case["result"] for case in saved_run["cases"]] == ["error", "error"]
    assert (saved_run["mode"], saved_run["model"]) == ("live", "gemini-3.5-flash-lite")
    assert saved_run["totals"]["errors"] == 2 and saved_run["totals"]["failed"] == 0
    assert "secret-key-123" not in json.dumps(saved_run)


def test_a_turn_that_never_reached_the_model_is_an_error(agent, monkeypatch, tmp_path):
    monkeypatch.setattr(run.agent, "run_turn", lambda db, ticket_id, text, only=None: TurnResult(
        turn_id="t", ticket_id=ticket_id, text="quota reached", provider=only))
    run.main(["--scripted", "--case", "unanswerable-emi"], tmp_path / "out")
    assert saved(tmp_path / "out")["cases"][0]["result"] == "error"


def test_a_live_run_without_a_key_saves_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert run.main(["--model", "groq"], tmp_path / "out") == 1
    assert not (tmp_path / "out").exists()
    assert "GROQ_API_KEY is not set" in capsys.readouterr().out
