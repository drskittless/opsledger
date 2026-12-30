"""Gemini and Groq behind one function. Both accept the OpenAI chat format.

Check both keys with a real two-step tool call:  uv run python -m app.llm
"""

import json
import os
import sys
import time
from typing import Any

import httpx

from app.models import LLMReply, LLMUnavailable, Provider, ToolCall

# provider: (URL, model, name of the key's environment variable)
LIVE: dict[Provider, tuple[str, str, str]] = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "gemini-3.5-flash-lite", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1/chat/completions",
             "openai/gpt-oss-120b", "GROQ_API_KEY"),
}
TIMEOUT_SECONDS = 45


def current_provider() -> Provider:
    """The first live provider that has a key, otherwise scripted replies."""
    for name, (_, _, key_name) in LIVE.items():
        if os.environ.get(key_name):
            return name
    return "scripted"


def complete(messages: list[dict[str, Any]], tools: list[dict[str, Any]], provider: Provider) -> LLMReply:
    if provider == "scripted":
        raise NotImplementedError("PLAN task 2.6")
    url, model, key_name = LIVE[provider]
    key = os.environ.get(key_name)
    if not key:
        raise LLMUnavailable(f"{key_name} is not set")

    started = time.monotonic()
    try:
        response = httpx.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": _for_provider(messages, provider), "tools": tools},
            timeout=TIMEOUT_SECONDS,
        )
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
