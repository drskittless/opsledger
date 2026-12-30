"""Pure eligibility engine: no database, no LLM, no clock. Rules: docs/SPEC.md section 4."""

from dataclasses import dataclass
from datetime import date

from app.models import Decision, OrderFacts, RuleRef

VERSION = "2026-11-15"  # change this whenever a rule changes, so open approvals are voided


@dataclass(frozen=True)
class Rule:
    ref: RuleRef
    values: dict[str, int | str]


RULES: dict[str, Rule] = {}  # filled by PLAN task 2.1


def evaluate(facts: OrderFacts, today: date) -> Decision:
    raise NotImplementedError("PLAN task 2.1")
