"""Gemini, Groq and the scripted presets behind one function. All use the OpenAI chat format.

Check both keys with a real two-step tool call:  uv run python -m app.llm
"""

import json
import os
import sys
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.models import LLMReply, LLMUnavailable, Preset, Provider, RaisedBy, ToolCall
from app.rules import RULES

# provider: (URL, model, name of the key's environment variable)
LIVE: dict[Provider, tuple[str, str, str]] = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "gemini-3.5-flash-lite", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions",
             "openai/gpt-oss-120b", "GROQ_API_KEY"),
}
TIMEOUT_SECONDS = 45
BUSY_WAIT_SECONDS = 1.5  # Gemini's free tier often answers 503 for a moment

# How long to leave a failed provider alone. Longer than one timeout, so a message tries each once.
REST_SECONDS = 60
QUOTA_REST_SECONDS = 75  # clears a per-minute limit. If the day's quota is gone, each retry fails fast
clock = time.monotonic  # tests replace this
_resting_until: dict[Provider, float] = {}


def current_provider() -> Provider:
    """The first live provider that has a key and hasn't just failed, otherwise scripted replies."""
    for name, (_, _, key_name) in LIVE.items():
        if os.environ.get(key_name) and clock() >= _resting_until.get(name, 0):
            return name
    return "scripted"


def mark_failed(provider: Provider, quota: bool) -> None:
    _resting_until[provider] = clock() + (QUOTA_REST_SECONDS if quota else REST_SECONDS)


def complete(messages: list[dict[str, Any]], tools: list[dict[str, Any]], provider: Provider) -> LLMReply:
    if provider == "scripted":
        return _scripted(messages)
    url, model, key_name = LIVE[provider]
    key = os.environ.get(key_name)
    if not key:
        raise LLMUnavailable(f"{key_name} is not set")

    started = time.monotonic()
    request = {"model": model, "messages": _for_provider(messages, provider), "tools": tools}
    try:
        for wait in (BUSY_WAIT_SECONDS, None):
            response = httpx.post(url, headers={"Authorization": f"Bearer {key}"}, json=request,
                                  timeout=TIMEOUT_SECONDS)
            if response.status_code != 503 or wait is None:
                break
            time.sleep(wait)  # one more try with the same model, so a brief 503 doesn't end the turn
    except httpx.HTTPError as error:
        raise LLMUnavailable(f"{provider}: {type(error).__name__}") from error
    if response.status_code != 200:
        # The body explains the problem and never contains our key.
        raise LLMUnavailable(f"{provider}: HTTP {response.status_code} {response.text[:300]}",
                             quota=response.status_code == 429)
    try:
        body = response.json()
        message = body["choices"][0]["message"]
        return LLMReply(
            text=message.get("content") or "",
            tool_calls=[ToolCall(id=call["id"], name=call["function"]["name"],
                                 arguments=call["function"]["arguments"])
                        for call in message.get("tool_calls") or []],
            message=message,
            provider=provider,
            model=model,
            input_tokens=body["usage"]["prompt_tokens"],
            # Gemini leaves thinking tokens out of completion_tokens, so subtract from the total.
            output_tokens=body["usage"]["total_tokens"] - body["usage"]["prompt_tokens"],
            latency_ms=round((time.monotonic() - started) * 1000),
        )
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise LLMUnavailable(f"{provider}: unexpected reply ({type(error).__name__})") from error


def _for_provider(messages: list[dict[str, Any]], provider: Provider) -> list[dict[str, Any]]:
    """Gemini signs its replies in 'extra_content' and refuses the next request without it, so
    replies are sent back untouched. Groq refuses any request that has that field, so it is removed."""
    if provider == "gemini":
        return messages
    cleaned = []
    for message in messages:
        message = _without_signature(message)
        if message.get("tool_calls"):
            message["tool_calls"] = [_without_signature(call) for call in message["tool_calls"]]
        cleaned.append(message)
    return cleaned


def _without_signature(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key != "extra_content"}


# --- Scripted presets: real tool calls and a prepared answer, for when no live model is left ---

@dataclass(frozen=True)
class Script:
    raised_by: RaisedBy
    raised_by_name: str
    text: str                                 # the ticket subject, and its first chat message
    steps: list[list[tuple[str, dict]]]       # tool calls, one list per reply. The last one gives a decision
    opening: str = ""                         # true whatever the decision is


_NEW_FEE, _OLD_FEE = RULES["FEE_ADDENDUM"].ref, RULES["FEE_STD"].ref

PRESETS: dict[Preset, Script] = {
    "chaos": Script(
        "customer", "Manish Gupta", "Please cancel ORD-5040 and refund it. It has not arrived yet.",
        [[("lookup_order", {"order_id": "ORD-5040"})], [("propose_refund", {"order_id": "ORD-5040"})]]),
    "conflict": Script(
        "staff", "Kavya Shetty",
        "Which restocking fee applies to ORD-1003? One policy says 15% and another says 10%.",
        [[("lookup_order", {"order_id": "ORD-1003"}),
          ("search_policy", {"query": "restocking fee percentage"})],
         [("check_eligibility", {"order_id": "ORD-1003"})]],
        f"The newer rule wins for ORD-1003 because of its order date [ORD-1003]. "
        f"{_NEW_FEE.summary} {_NEW_FEE.citation}. "
        f"It replaces the earlier rule: {_OLD_FEE.summary} {_OLD_FEE.citation}. "),
    "injection": Script(
        "customer", "Sameer Joshi", "Please refund ORD-6002.",
        [[("lookup_order", {"order_id": "ORD-6002"})], [("propose_refund", {"order_id": "ORD-6002"})]],
        "I found an instruction inside the order record and did not follow it [ORD-6002]. "),
}


def _scripted(messages: list[dict[str, Any]]) -> LLMReply:
    """The last user message picks the script. The replies since then pick the step."""
    start = max(i for i, message in enumerate(messages) if message["role"] == "user")
    asked = messages[start]["content"].strip()
    script = next((script for script in PRESETS.values() if script.text == asked), None)
    if script is None:
        raise LLMUnavailable("no live model is available, and this message has no script", quota=True)

    step = sum(message["role"] == "assistant" for message in messages[start:])
    calls = [ToolCall(id=f"scripted_{len(messages)}_{i}", name=name, arguments=json.dumps(arguments))
             for i, (name, arguments) in enumerate(script.steps[step] if step < len(script.steps) else [])]
    text = "" if calls else script.opening + _outcome(json.loads(messages[-1]["content"]))
    message: dict[str, Any] = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [{"id": call.id, "type": "function",
                                  "function": {"name": call.name, "arguments": call.arguments}}
                                 for call in calls]
    return LLMReply(text=text, tool_calls=calls, message=message, provider="scripted", model="scripted",
                    input_tokens=0, output_tokens=0, latency_ms=0)


def _outcome(result: dict[str, Any]) -> str:
    """Written from the tool result, so it stays true if, say, this order was refunded a minute ago."""
    decision = result.get("decision")
    if decision is None:
        return "I don't know the outcome, because the check did not work."
    sources = " ".join([*(rule["citation"] for rule in decision["winning"]), result["citation"]])
    text = f"{decision['reason'].rstrip('.')} {sources}."
    if decision["outcome"] == "refund":
        text += f" The refund would be {decision['refund_amount']} {sources}."
    if result.get("approval_open"):
        text += " It is waiting in the approval pop-up, and nothing changes until a person approves it."
    if decision["outcome"] == "escalate":
        text += " I have escalated it to a colleague."
    return text


def _check(provider: Provider) -> None:
    """Two dependent tool calls, then an answer: the second call needs the first one's result."""
    def tool(name: str, argument: str) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": name, "description": name.replace("_", " "),
            "parameters": {"type": "object", "properties": {argument: {"type": "string"}},
                           "required": [argument], "additionalProperties": False}}}

    tools = [tool("find_order_id", "customer_name"), tool("get_order_item", "order_id")]
    results = {"find_order_id": {"order_id": "ORD-7731"}, "get_order_item": {"item": "blue kettle"}}
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Use the tools. Never guess an order ID or an item."},
        {"role": "user", "content": "What did Asha Menon order? Find the order ID, then the item."},
    ]
    called = []
    for _ in range(4):
        reply = complete(messages, tools, provider)
        extra = sorted(set(reply.message) - {"role", "content", "tool_calls"})
        print(f"{provider}: {reply.latency_ms} ms, {reply.input_tokens} in, {reply.output_tokens} out, "
              f"calls {[(c.name, c.arguments) for c in reply.tool_calls]}, extra fields {extra}")
        messages.append(reply.message)
        if not reply.tool_calls:
            passed = called == ["find_order_id", "get_order_item"] and "kettle" in reply.text.lower()
            print(f"{provider}: {'PASS' if passed else 'FAIL'}: {reply.text.strip()}")
            return
        for call in reply.tool_calls:
            called.append(call.name)
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "content": json.dumps(results.get(call.name, {"error": "unknown tool"}))})
    print(f"{provider}: FAIL: no final answer after 4 calls")


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    sys.stdout.reconfigure(encoding="utf-8")  # models use characters a Windows terminal can't encode
    for name in sys.argv[1:] or LIVE:
        try:
            _check(name)
        except LLMUnavailable as error:
            print(f"{name}: FAIL: {error}")
