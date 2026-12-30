"""Pure eligibility engine: no database, no LLM, no clock. Rules: docs/SPEC.md section 4."""

from datetime import date

from app.models import Decision, OrderFacts

VERSION = "2026-11-15"  # change this whenever a rule changes, so open approvals are voided


def evaluate(facts: OrderFacts, today: date) -> Decision:
    raise NotImplementedError("PLAN task 2.1")
