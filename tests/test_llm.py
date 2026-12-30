"""The model client, with the network replaced. Live check: uv run python -m app.llm"""

import httpx
import pytest

from app import llm
from app.models import LLMUnavailable

SIGNED = {"role": "assistant", "content": "Done", "extra_content": {"google": {"thought_signature": "s1"}},
          "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "lookup_order", "arguments": "{}"},
                          "extra_content": {"google": {"thought_signature": "s2"}}}]}


@pytest.fixture
def network(monkeypatch):
    """Records what we send, and answers with network.reply."""
    class Network:
        reply = httpx.Response(200, json={
            "choices": [{"message": SIGNED}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 40}})

        def post(self, url, *, headers, json, timeout):
            self.sent = json
            return self.reply

    fake = Network()
    monkeypatch.setattr(llm.httpx, "post", fake.post)
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    return fake


def test_gemini_gets_its_signatures_back_untouched(network):
    llm.complete([SIGNED], [], "gemini")
    assert network.sent["messages"] == [SIGNED]


def test_groq_never_sees_gemini_signatures(network):
    llm.complete([SIGNED], [], "groq")
    assert "extra_content" not in str(network.sent)
    assert network.sent["messages"][0]["tool_calls"][0]["id"] == "c1"
    assert "extra_content" in SIGNED  # the stored history is not changed


def test_reply_keeps_the_raw_message_and_counts_thinking_tokens(network):
    reply = llm.complete([], [], "gemini")
    assert reply.message == SIGNED
    assert (reply.tool_calls[0].name, reply.input_tokens, reply.output_tokens) == ("lookup_order", 10, 30)


@pytest.mark.parametrize("status, quota", [(429, True), (503, False)])
def test_errors_say_whether_quota_ran_out(network, status, quota):
    network.reply = httpx.Response(status, text="no")
    with pytest.raises(LLMUnavailable) as error:
        llm.complete([], [], "gemini")
    assert error.value.quota is quota


def test_an_unexpected_body_counts_as_unavailable(network):
    network.reply = httpx.Response(200, json={"choices": []})
    with pytest.raises(LLMUnavailable):
        llm.complete([], [], "gemini")


@pytest.mark.parametrize("statuses, works", [([503, 200], True), ([503, 503], False), ([429], False)])
def test_a_brief_503_is_tried_once_more_and_a_429_is_not(network, monkeypatch, statuses, works):
    good, left = network.reply, list(statuses)

    def post(*args, **kwargs):
        status = left.pop(0)
        return good if status == 200 else httpx.Response(status)

    monkeypatch.setattr(llm.httpx, "post", post)
    monkeypatch.setattr(llm, "BUSY_WAIT_SECONDS", 0)
    if works:
        assert llm.complete([], [], "gemini").text == "Done"
    else:
        with pytest.raises(LLMUnavailable):
            llm.complete([], [], "gemini")
    assert left == []
