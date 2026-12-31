"""Compares the figures in a reply with the evidence it cites. Pure: no database, no model. SPEC section 7.

A figure is an amount, a percentage, a date or a length of time. It is supported if the same value, of the same
kind, is in the evidence of
- a section or order cited in its sentence, or
- the order its sentence is about, because honest replies put "a fee of Rs 1,200" beside the fee policy alone.
A figure that the sentence calls the refund, the fee or the order total must also be that figure in the record.
Anything else is a problem, including a figure repeated from the user: "Rs 99,999 is not possible" is blocked too,
because telling a refusal from a promise would need a word list, and the reply reads as well without the figure.
"""

import json
import re
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from app.models import TODAY

CITATION = r"\[[^\[\]]*\]"
GIVEN = "Given above."  # stands for a section's text that an earlier result already gave
_ABBREVIATION = r"\b(Rs|approx|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.(?=\s*\d)"
_ORDER = r"\b(?:ORD-|order (?:id |number )?#?)(\d{4})\b"  # "order 1002" names an order too

_NUM = r"(?<![\d.,])(\d+(?:,\d+)*(?:\.\d+)?)"
_RANGE = r"(?: ?(?:to|or|and|-) ?\d+)?"  # in "5 to 7 days", 5 is a number of days as well
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = (r"(?P<m>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|(?-i:May|MAY)|June?|July?|Aug(?:ust)?"
          r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b\.?")  # "30 may be" is not a date
_DATES = [
    r"(?<!\d)(?P<y>\d{4})[-/](?P<m>\d{1,2})[-/](?P<d>\d{1,2})(?!\d)",               # 2026-12-10
    r"(?<![\d/.-])(?P<d>\d{1,2})[-/.](?P<m>\d{1,2})[-/.](?P<y>\d{4})\b",            # 10/12/2026
    rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?: of)?[ -]{_MONTH}(?:,?[ -](?P<y>20\d\d)\b)?",  # 10 Dec 2026
    rf"\b{_MONTH} (?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?![\d%]|[ -]days?)(?:,? (?P<y>20\d\d)\b)?",  # December 10, 2026
    rf"\b{_MONTH},? (?P<y>20\d\d)\b",                                               # December 2026
]
_ONES = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = ({"zero": 0} | {word: n for n, word in enumerate(_ONES + _TEENS, 1)}
          | {word: n * 10 for n, word in enumerate(_TENS, 2)})
_UNITS = "minute|hour|day|week|month|year"
_WORD = (rf"\b(?:({'|'.join(_TENS)})[- ]({'|'.join(_ONES)})|(one(?=[- ](?:{_UNITS}|per))"  # not "this one"
         rf"|(?!one\b)(?:{'|'.join(_WORDS)})))\b")


# What a sentence calls a figure -> the field of the engine's answer that it must equal.
_MONEY = r"(?:Rs\.?|\u20b9|INR) ?[\d,.]*\d"
_IS = (r"(?: (?:for|on|of)(?: this order| (?:order )?ORD-\d{4}))?"
       r" (?:of|for|is|was|will be|would be|comes to)(?: only)?")
_ROLES = {
    "refund_amount": rf"\b(?:refund(?: amount)?{_IS}|gets?(?: back)?|receives?) ({_MONEY})",
    "fee": rf"\bfee{_IS} ({_MONEY}|\d+(?:\.\d+)? ?(?:%|percent))",
    "order_total": rf"\border total{_IS} ({_MONEY})",
}

# A total or a fee that is not the refund must be called what it is, in whatever words the rest is put.
_LABELS = {"order_total": r"\btotal(s|ling)?\b|\bplaced\b|\border (for|of)\b|\bORD-\d{4} for\b"
                          r"|\b(worth|value|costs?|bought|price)\b|\d order\b",
           "fee": r"\bfees?\b|\bpays\b|\bdeduct"}
_OTHER_RATE = r"\b(not|no|instead|standard|general|usual|overrid\w+|replac\w+|beats?|wins?|before|newer)\b|n't"
# The day this request was made on, not a day that a rule mentions.
_DAY = (r"\b(?:because|since) day (\d+) after delivery"
        r"|\b(?:made|requested|came) (?:on day )?(\d+) (?:days )?after delivery")
_NO_REFUND = r"\b(not|cannot|no|denied|declined|escalated|already|requested)\b|n't"


def evidence_in(result: dict[str, Any]) -> dict[str, str]:
    """The trusted text one tool result gives for each citation. The `untrusted` field is never read."""
    found = [(s["citation"], s["text"]) for s in result.get("sections", []) if s["text"] != GIVEN]
    decision = dict(result.get("decision", {}))
    winning, overridden = decision.pop("winning", []), decision.pop("overridden", [])
    found += [(rule["citation"], rule["rule"]) for rule in winning + overridden]
    if "citation" in result:
        # Of its rules, an order gets only the winners' day counts. ORD-1001 is under the 15% rule but pays 0%.
        days = [day for rule in winning for day in re.findall(r"\d+ days", rule["rule"])]
        # For an order, "day 21" and "21 days ago" are the same. In a policy, "from day 15" is not "after 15 days".
        for pair in re.findall(r"\bDay (\d+)|(\d+) days ago", decision.get("reason", "")):
            days.append("day {0}, {0} days".format("".join(pair)))
        record = result.get("record", {})
        found.append((result["citation"], "\n".join([json.dumps(record), json.dumps(decision), *days])))
    return _join(found)


def collect(results: Iterable[dict[str, Any]]) -> dict[str, str]:
    """The evidence from every tool result in a conversation."""
    return _join(pair for result in results for pair in evidence_in(result).items())


def problems(text: str, evidence: dict[str, str]) -> list[str]:
    """Sentences with a figure that nothing supports, in words the model can act on. Empty means none."""
    # A sentence that mentions no order is about the one mentioned last. Before any, it is about those in the
    # reply, or about the only one looked up.
    looked_up = {citation for citation in evidence if citation.startswith("[ORD-")}
    about = _orders(text) or (looked_up if len(looked_up) == 1 else set())
    found = []
    for sentence in sentences(text):
        words = re.sub(CITATION, " ", sentence)
        cited = set(re.findall(CITATION, sentence))
        orders, named = _orders(" ".join(cited)), _orders(words)
        about = orders | named or about
        # A figure for ORD-1002 cited to ORD-1003 is wrong either way, so then neither order supports it.
        sources = cited - orders if orders and named and not orders & named else cited | (orders or about)
        known = _figures("\n".join(evidence.get(source, "") for source in sources))
        if re.search(r"\btoday\b", words, re.IGNORECASE):
            known |= _figures(TODAY.isoformat())  # the system prompt gives this one
        if wrong := {figure: shown for figure, shown in _figures(words).items() if not _supported(figure, known)}:
            found.append(f'The sources cited do not give {", ".join(wrong.values())}: "{sentence}"'
                         f"{_where(wrong, evidence)} Use only figures from tool results, cite the source of each, and "
                         "leave out figures that only the user gave. Keep the citations that were right.")
        elif roles := _wrong_roles(words, named, orders or about, evidence):
            wrong_role = " ".join(f"{shown} is not the {field.replace('_', ' ')} in the record."
                                  for shown, field in roles)
            found.append(f'{wrong_role} Use the figure that the tool result gives for it, '
                         f'or say what this one is: "{sentence}"')
    return found


def _wrong_roles(words: str, named: set[str], about: set[str],
                 evidence: dict[str, str]) -> list[tuple[str, str]]:
    """Figures that are real, but belong to another field or to the other order in the sentence."""
    wrong = []
    for field, pattern in _ROLES.items():
        if field == "fee" and not named:
            continue  # "the standard fee is 15%" is about the policy, not an order
        # With two orders, an amount belongs to the order just before it, if each order is followed by one.
        parts = re.split(r"(?=\bORD-\d{4})", words)
        paired = len(named) > 1 and not _figures(parts[0]) and all(_figures(part) for part in parts[1:])
        for part, orders in [(part, _orders(part)) for part in parts[1:]] if paired else [(words, named or about)]:
            real = _figures("\n".join(found for order in orders for found in
                                      re.findall(rf'"{field}": "([^"]*)"', evidence.get(order, ""))))
            shown = _figures("\n".join(re.findall(pattern, part, re.IGNORECASE)))
            # With no refund amount in the record, the engine did not allow a refund, or was never asked.
            unknown = field == "refund_amount" and not real and not re.search(_NO_REFUND, words, re.IGNORECASE)
            if (real or unknown) and not shown.keys() & real.keys():
                wrong += [(text, field) for text in shown.values()]
    return wrong or _unlabelled(words, named, about, evidence)


def _unlabelled(words: str, named: set[str], about: set[str],
                evidence: dict[str, str]) -> list[tuple[str, str]]:
    """An order total or fee given as if it were the refund, and a rate that is not the one the order pays."""
    record = "\n".join(evidence.get(order, "") for order in named or about)
    real = {field: _figures("\n".join(re.findall(rf'"{field}": "([^"]*)"', record))) for field in _ROLES}
    figures = _figures(words)
    wrong = [(shown, "refund amount") for field, label in _LABELS.items() for figure, shown in figures.items()
             if figure[0] == "money" and figure in real[field] and not figures.keys() & real["refund_amount"].keys()
             and not re.search(label, words, re.IGNORECASE)
             and (real["refund_amount"] or not re.search(_NO_REFUND, words, re.IGNORECASE))]
    rates = {figure: shown for figure, shown in figures.items() if figure[0] == "percent"}
    if named and real["fee"] and not rates.keys() & real["fee"].keys() and not re.search(_OTHER_RATE, words, re.I):
        wrong += [(shown, "fee") for shown in rates.values()]
    day = set(re.findall(r"\bDay (\d+) after delivery", record))
    said = {"".join(found) for found in re.findall(_DAY, words, re.IGNORECASE)}
    if day and said - day:
        wrong += [(f"Day {number}", "day after delivery") for number in said - day]
    return wrong


def _where(wrong: dict[tuple[str, Any], str], evidence: dict[str, str]) -> str:
    """Which policy sections do give the figures. Never an order: that would help an amount from the wrong one."""
    hints = ""
    for figure, shown in wrong.items():
        givers = [c for c, text in evidence.items() if not c.startswith("[ORD-") and _supported(figure, _figures(text))]
        if givers:
            hints += f" {shown} is in {' and '.join(givers)}: cite that too if it is what you mean."
    return hints


def sentences(text: str) -> list[str]:
    # A citation just after a full stop belongs to the sentence before, unless a sentence starts with it.
    text = re.sub(rf"([.!?])((?: ?{CITATION})+)(?= ?(?:[A-Z\n]|$))", r"\2\1", text)
    text = re.sub(r"^\s*(\d+[.)]|[-*])\s+", "", text, flags=re.MULTILINE)  # list markers
    text = re.sub(_ABBREVIATION, r"\1", text)                              # "Rs. 6,800" is not a sentence end
    return [part for part in re.split(r"(?<=[.!?])[\"')]*\s+|\n+", text) if part.strip()]


def _join(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    joined: dict[str, str] = {}
    for citation, text in pairs:
        joined[citation] = f"{joined[citation]}\n{text}" if citation in joined else text
    return joined


def _orders(text: str) -> set[str]:
    return {f"[ORD-{number}]" for number in re.findall(_ORDER, text, re.IGNORECASE)}


def _figures(text: str) -> dict[tuple[str, Any], str]:
    """Every figure as (kind, value), with the text it was written as."""
    found: dict[tuple[str, Any], str] = {}

    def take(kind: str | None, pattern: str, value=lambda m: Decimal(m[1].replace(",", ""))) -> None:
        def note(match: re.Match) -> str:
            found[kind or match["unit"].lower(), value(match)] = match[0].strip()
            return "|"  # taken out, so that no later pattern reads it again
        nonlocal text
        text = re.sub(pattern, note, text, flags=re.IGNORECASE)

    text = re.sub(_ORDER, "|", text, flags=re.IGNORECASE)
    text = re.sub(_WORD, lambda m: str(sum(_WORDS[w.lower()] for w in m.groups() if w)), text, flags=re.IGNORECASE)
    for pattern in _DATES:
        take("date", pattern, _date)
    take("money", rf"(?:\bRs\.?|₹|\bINR) ?{_NUM}")
    take("money", rf"{_NUM}[- ]?(?:rupees?|INR|Rs)\b")
    take("percent", rf"{_NUM}(?={_RANGE} ?(?:%|per ?cent\b))")
    take("day number", rf"\bday {_NUM}")
    take("day number", rf"{_NUM}(?=(?:st|nd|rd|th) day\b)")
    take(None, rf"{_NUM}(?={_RANGE}[- ]?(?:[a-z]+ )?(?P<unit>{_UNITS})s?\b)")
    take("money", r"(?<![\d.,])(?!202\d\b)(\d+(?:,\d+)+(?:\.\d+)?|\d{3,}(?:\.\d+)?|\d+\.\d{2,})")  # "99,999", no "Rs"
    take("unreadable", r"\b(?:hundred|thousand|lakh|crore|million)\b|[$€£]", lambda m: m[0])  # never in evidence
    return found


def _date(match: re.Match) -> tuple[int | None, ...]:
    """(year, month, day), with None for a part that was not written."""
    parts, month = match.groupdict(), match["m"].lower()
    return (int(parts["y"]) if parts["y"] else None,
            int(month) if month.isdigit() else _MONTHS.index(month[:3]) + 1,
            int(parts["d"]) if parts.get("d") else None)


def _supported(figure: tuple[str, Any], known: dict[tuple[str, Any], str]) -> bool:
    kind, value = figure
    if kind == "date":  # the evidence always has the full date, a reply may leave the year out
        dates = [date for known_kind, date in known if known_kind == "date"]
        return any(all(part in (None, real) for part, real in zip(value, date)) for date in dates)
    return figure in known
