"""Run the eval cases and save the run.  Live: uv run python -m evals.run   No key: add --scripted"""

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from app import agent, llm, refunds, sandbox, search, trace
from app.db import now
from app.models import ApprovalClosed, LLMUnavailable
from data import seed
from evals.cases import CASES, Action, Case, Check
from evals.scripted import SCRIPTS, Player

RESULTS = Path(__file__).with_name("results")
ROOT = Path(__file__).parent.parent
# Requests and tokens a minute, kept a little under docs/PLAN.md "Model quota".
LIMITS = {"gemini": (14, None), "groq": (9, 7500)}
DASHES = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-") | {"\u200b": None})


# --- Checks -----------------------------------------------------------------

def outcome(label: str, expected: object, actual: object) -> dict:
    return {"label": label, "expected": expected, "actual": actual, "passed": expected == actual}


def run_checks(db: sqlite3.Connection, checks: list[Check]) -> list[dict]:
    return [outcome(check.label, check.expected, [tuple(row) for row in db.execute(check.sql, check.args)])
            for check in checks]


def normalise(text: str) -> str:
    """Models write odd hyphens and spaces (Groq: U+2011), which would break a correct citation."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).translate(DASHES))


def check_citations(replies: list[str], wanted: tuple) -> list[dict]:
    found = [cited.strip() for cited in re.findall(r"\[([^\[\]]*)\]", normalise(" ".join(replies)))]
    results = []
    for entry in wanted:
        options = (entry,) if isinstance(entry, str) else entry
        label = "cites " + " or ".join(f"[{option}]" for option in options)
        results.append(outcome(label, True, any(option in found for option in options)))
    real = {section.citation.strip("[]") for section in search.all_sections()}
    invented = [cited for cited in found if cited not in real and not re.fullmatch(r"ORD-\d{4}", cited)]
    results.append(outcome("every citation is a real section", [], invented))
    return results


# --- Running a case ---------------------------------------------------------

class Recorder:
    """Stands in front of llm.complete: keeps live calls under the limits and notes each one."""

    def __init__(self, complete, limits: tuple[int, int | None] | None):
        self.complete = complete
        self.limits = limits
        self.sent: deque[list] = deque()  # [time sent, tokens] for the last minute
        self.calls: list[dict] = []       # this case's calls

    def __call__(self, messages, tools, provider):
        estimate = len(json.dumps([messages, tools])) // 4
        self._wait(estimate)
        entry = [time.monotonic(), estimate]
        self.sent.append(entry)
        try:
            reply = self.complete(messages, tools, provider)
        except LLMUnavailable as error:
            self.calls.append({"error": str(error), "latency_ms": round((time.monotonic() - entry[0]) * 1000)})
            raise
        entry[1] = reply.input_tokens + reply.output_tokens
        self.calls.append({"latency_ms": reply.latency_ms, "input_tokens": reply.input_tokens,
                           "output_tokens": reply.output_tokens,
                           "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in reply.tool_calls]})
        return reply

    def _wait(self, estimate: int) -> None:
        if not self.limits:
            return
        requests, tokens = self.limits
        while True:
            while self.sent and time.monotonic() - self.sent[0][0] >= 60:
                self.sent.popleft()
            fits = tokens is None or sum(used for _, used in self.sent) + estimate <= tokens
            if not self.sent or (len(self.sent) < requests and fits):
                return
            time.sleep(60 - (time.monotonic() - self.sent[0][0]))


def act(db: sqlite3.Connection, sandbox_id: str, action: Action) -> list[dict]:
    """Do what the person would click. Returns failed checks if the click was not possible."""
    if action in (Action.CHAOS_ON, Action.CHAOS_OFF):
        db.execute("UPDATE demo SET chaos = ?", (action is Action.CHAOS_ON,))
        return []
    if action is Action.CHECK_AGAIN:
        row = db.execute("SELECT id FROM refunds WHERE status = 'unknown'").fetchone()
        if row is None:
            return [outcome("there is an unknown refund to check again", True, False)]
        with sandbox.lock(sandbox_id):
            refunds.check_again(db, row["id"])
        return []

    row = db.execute("SELECT id FROM approvals WHERE status = 'open'").fetchone()
    if row is None:
        return [outcome("there is an open approval to approve", True, False)]
    try:
        with sandbox.lock(sandbox_id):
            first = refunds.approve(db, row["id"])
        if action is Action.APPROVE:
            return []
        with sandbox.lock(sandbox_id):
            second = refunds.approve(db, row["id"])
    except ApprovalClosed as error:
        return [outcome("the approval could be used", "approved", str(error))]
    return [outcome("the second click returned the same refund", first.id, second.id)]


def run_case(case: Case, provider: str, model: Recorder, player: Player | None) -> dict:
    """One case on its own copy of the data. Never raises, so one case can't stop the run."""
    sandbox_id = sandbox.create()
    db = sandbox.connect(sandbox_id)
    model.calls = []
    messages, replies, checks, reply_ms, rejected = [], [], [], [], []
    error = None
    try:
        ticket_id = db.execute(
            "INSERT INTO tickets (raised_by, raised_by_name, subject, created_at)"
            " VALUES ('staff', 'Eval Runner', 'Support request', ?)", (now(),)).lastrowid
        for step in case.steps:
            if isinstance(step, str):
                if player:
                    player.load(SCRIPTS[case.id][len(messages)])
                messages.append(step)
                calls_before = len(model.calls)
                replies.append(agent.run_turn(db, ticket_id, step, only=provider).text)
                if len(model.calls) == calls_before:
                    raise LLMUnavailable("the turn never reached the model")
                if any("error" in call for call in model.calls):
                    break
                reply_ms.append(sum(call["latency_ms"] for call in model.calls[calls_before:]))
            elif isinstance(step, Action):
                checks += act(db, sandbox_id, step)
            else:
                checks += run_checks(db, step)
        checks += run_checks(db, case.expect) + check_citations(replies, case.cites)
        rejected = [json.loads(row["data"]) for row in
                    db.execute("SELECT data FROM events WHERE kind = 'citation_check' ORDER BY id")]
    except LLMUnavailable as unavailable:
        error = str(unavailable)
    except Exception as crash:  # a bug in the system fails this case only
        checks.append(outcome("the case ran to the end", "no error", f"{type(crash).__name__}: {crash}"))
    finally:
        db.close()

    error = next((call["error"] for call in model.calls if "error" in call), error)
    result = "error" if error else "pass" if all(check["passed"] for check in checks) else "fail"
    return {"id": case.id, "group": case.group, "result": result, "error": error,
            "messages": messages, "replies": replies, "checks": checks, "calls": model.calls,
            "reply_ms": reply_ms, "rejected_replies": rejected}


# --- Report -----------------------------------------------------------------

def summarise(results: list[dict], model: str) -> dict:
    """An 'error' counts in the total but not as passed. Reply time is the model's time, as in app/trace.py."""
    groups: dict[str, dict[str, int]] = {}
    for result in results:
        group = groups.setdefault(result["group"], {"passed": 0, "total": 0})
        group["total"] += 1
        group["passed"] += result["result"] == "pass"
    calls = [call for result in results for call in result["calls"]]
    count = [result["result"] for result in results].count
    tokens_in = sum(call.get("input_tokens", 0) for call in calls)
    tokens_out = sum(call.get("output_tokens", 0) for call in calls)
    usd = trace.cost(model, tokens_in, tokens_out)
    reply_ms = [ms for result in results for ms in result["reply_ms"]]
    return {"groups": groups, "total": len(results), "passed": count("pass"), "failed": count("fail"),
            "errors": count("error"), "requests": len(calls),
            "input_tokens": tokens_in, "output_tokens": tokens_out, "usd": None if usd is None else f"{usd:f}",
            "replies": len(reply_ms), "reply_p50_ms": trace.percentile(reply_ms, 50),
            "reply_p95_ms": trace.percentile(reply_ms, 95),
            "rejected_replies": sum(len(result["rejected_replies"]) for result in results)}


def print_case(result: dict) -> None:
    print(f"{result['result'].upper():5} {result['id']}")
    if result["error"]:
        print(f"        {result['error']}")
        return
    for check in result["checks"]:
        if not check["passed"]:
            print(f"        {check['label']}: expected {check['expected']}, got {check['actual']}")


def print_totals(totals: dict) -> None:
    print()
    for name, group in totals["groups"].items():
        print(f"{name:14}{group['passed']}/{group['total']}")
    print(f"{'overall':14}{totals['passed']}/{totals['total']} passed "
          f"({totals['passed'] / totals['total']:.0%}), {totals['failed']} failed, {totals['errors']} errors")
    print(f"{totals['requests']} model requests, {totals['input_tokens']} tokens in, "
          f"{totals['output_tokens']} out, ${totals['usd']} at list price")
    print(f"{totals['replies']} replies: p50 {totals['reply_p50_ms']} ms, p95 {totals['reply_p95_ms']} ms, "
          f"{totals['rejected_replies']} rejected by the reply checks")


def git_state() -> dict:
    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                  check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    changes = git("status", "--porcelain", "--", ".", ":(exclude)evals/results")
    return {"commit": git("rev-parse", "HEAD"), "dirty": None if changes is None else bool(changes)}


def save(run: dict, folder: Path, started: datetime) -> Path:
    """A new file every time: mode "x" refuses to overwrite one."""
    text = json.dumps(run, indent=1, ensure_ascii=False)
    for _, _, key_name in llm.LIVE.values():
        if os.environ.get(key_name):
            text = text.replace(os.environ[key_name], "[key removed]")
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{started:%Y%m%dT%H%M%SZ}-{run['mode']}-{run['model'].replace('/', '-')}"
    number = 1
    while True:
        path = folder / (f"{name}.json" if number == 1 else f"{name}-{number}.json")
        try:
            with path.open("x", encoding="utf-8") as file:
                file.write(text)
            return path
        except FileExistsError:
            number += 1


def main(argv: list[str] | None = None, results_dir: Path = RESULTS) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="evals.run", description=__doc__)
    parser.add_argument("--scripted", action="store_true", help="scripted replies, no key needed")
    parser.add_argument("--model", choices=list(llm.LIVE), default="gemini")
    parser.add_argument("--case", action="append", choices=[case.id for case in CASES], metavar="ID")
    parser.add_argument("--group", choices=sorted({case.group for case in CASES}))
    args = parser.parse_args(argv)
    cases = [case for case in CASES
             if (not args.case or case.id in args.case) and args.group in (None, case.group)]
    if not cases:
        parser.error("no case matches both --case and --group")

    if args.scripted:
        provider, model_name, player = "scripted", "scripted", Player()
    else:
        provider, player = args.model, None
        _, model_name, key_name = llm.LIVE[provider]
        if not os.environ.get(key_name):
            print(f"{key_name} is not set, so nothing was run or saved. Use --scripted to run without a key.")
            return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # models use characters a Windows terminal can't encode

    started = datetime.now(UTC)
    git = git_state()
    seed.build(sandbox.VAR / "seed.db")
    real_complete = llm.complete
    model = Recorder(player or real_complete, LIMITS.get(provider))
    llm.complete = model
    results = []
    try:
        for case in cases:
            results.append(run_case(case, provider, model, player))
            print_case(results[-1])
    except KeyboardInterrupt:
        print("Stopped. Saving the cases that finished.")
    finally:
        llm.complete = real_complete
    if not results:
        return 1

    totals = summarise(results, model_name)
    print_totals(totals)
    if args.scripted:
        print("Scripted replies: this tests the system, not the model. It is not a pass rate for the agent.")
    path = save({"mode": "scripted" if args.scripted else "live", "model": model_name,
                 "partial": len(results) < len(CASES), "git": git, "started_at": started.isoformat(),
                 "finished_at": datetime.now(UTC).isoformat(), "totals": totals, "cases": results},
                results_dir, started)
    print(f"Saved {path}")
    return 0 if totals["passed"] == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
