import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import search

DOCS = {
    "Refund Policy", "Restocking Fees", "Addendum 2026-11", "Warranty and Defects",
    "Account Tier Rules", "Regional Exceptions", "Cancellations", "Shipping and SLA",
    "Fraud Escalation", "Approvals and Limits", "Policy Precedence",
}


def top(query):
    return [(s.doc, s.section) for s in search.search(query)]


def test_exactly_the_eleven_documents_are_indexed():
    assert {s.doc for s in search.all_sections()} == DOCS
    on_disk = {p.name for p in search.POLICY_DIR.glob("*.md")} - {"AGENTS.md"}
    assert len(search.FILES) == 11 and set(search.FILES) == on_disk


def test_folder_instructions_are_never_indexed():
    assert "AGENTS.md" not in search.FILES
    assert not any("this folder" in s.text.lower() for s in search.all_sections())
    assert search.search("pytest Markdown") == []


def test_sections_are_numbered_once_and_short():
    sections = search.all_sections()
    assert max(Counter((s.doc, s.section) for s in sections).values()) == 1
    for s in sections:
        assert s.text and len(s.text.split()) <= 90, s.citation
        assert s.score == 0


def test_rule_lines_match_the_engine():
    from app import rules

    found = {}
    for s in search.all_sections():
        lines = s.text.splitlines()
        for line in lines:
            if line.startswith("Rule:"):
                assert line == lines[-1], s.citation
                rule_id, *pairs = line.removeprefix("Rule:").split()
                assert rule_id not in found
                values = {name: int(v) if v.isdigit() else v
                          for name, v in (pair.split("=") for pair in pairs)}
                found[rule_id] = (s.doc, s.section, values)
    # No Rule line may sit outside a numbered section, where the loop above can't see it.
    files = [(search.POLICY_DIR / name).read_text(encoding="utf-8") for name in search.FILES]
    assert sum(text.count("Rule:") for text in files) == len(found)
    assert found == {i: (r.ref.doc, r.ref.section, r.values) for i, r in rules.RULES.items()}


@pytest.mark.parametrize("query, doc, section", [
    ("How long do I have to return an order after delivery?", "Refund Policy", "2.1"),
    ("Can this order be refunded a second time?", "Refund Policy", "3.1"),
    ("What is the standard restocking fee?", "Restocking Fees", "2.1"),
    ("Restocking fee for an order placed in late November 2026", "Addendum 2026-11", "1.1"),
    ("Does an Enterprise customer pay a restocking fee?", "Account Tier Rules", "2.1"),
    ("The item is defective, is there a fee?", "Warranty and Defects", "2.1"),
    ("How many days for a delivery to a remote region?", "Regional Exceptions", "2.1"),
    ("Cancel an order that has not been delivered yet", "Cancellations", "2.1"),
    ("My parcel got lost in transit", "Shipping and SLA", "3.1"),
    ("The account is on a fraud hold, can we refund it?", "Fraud Escalation", "2.1"),
    ("Refund for a high value order above Rs 50,000", "Approvals and Limits", "2.1"),
    ("Which orders does the addendum replace the fee for?", "Policy Precedence", "2.3"),
    ("Enterprise waiver or general fee: which rule beats the other?", "Policy Precedence", "2.2"),
])
def test_right_section_is_in_the_top_four(query, doc, section):
    assert (doc, section) in top(query)


@pytest.mark.parametrize("query", [
    "restocking fee", "What is the restocking fee for this order?", "restocking fee percentage",
])
def test_both_sides_of_the_fee_conflict_come_back(query):
    hits = top(query)
    assert ("Restocking Fees", "2.1") in hits and ("Addendum 2026-11", "1.1") in hits


def test_scores_are_higher_for_better_matches():
    hits = search.search("remote region refund window", k=3)
    assert len(hits) == 3
    assert [s.score for s in hits] == sorted((s.score for s in hits), reverse=True)
    assert all(s.score > 0 for s in hits)


@pytest.mark.parametrize("query", [
    "", "   ", '"', 'fee "', "*", "fee*", ":", "doc:fee", "-fee", "(", ")", "((fee", "AND", "OR",
    "NOT", "NEAR", "NEAR(fee refund, 2)", "fee AND", "^fee", "{heading body}: fee", "a + b",
    "'; DROP TABLE policy; --", "\x00", "\ud800", "refund_window", "₹50,000?",
])
def test_hostile_queries_do_not_raise(query):
    search.search(query)


def test_nothing_matching_returns_nothing():
    assert search.search("zebra xylophone") == []
    assert search.search("what is the") == []


def test_search_works_from_several_threads():
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(top, ["restocking fee"] * 50))
    assert results == [top("restocking fee")] * 50


def test_unanswerable_topics_are_absent():
    text = "\n".join(f"{s.doc} {s.heading} {s.text}" for s in search.all_sections())
    absent = r"price.?match|competitor|e-?mail|\bemis?\b|instal+ment|payment plan"
    assert re.findall(absent, text, re.IGNORECASE) == []
