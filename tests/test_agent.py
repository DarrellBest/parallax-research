"""Tests for agent.run — the 3-turn loop.

Uses a fake Ollama client to avoid hitting the real server.
"""
from types import SimpleNamespace
from typing import Any

import pytest

from parallax import agent as agent_mod


def _make_response(content: str = "", thinking: str = "", tool_calls=None):
    """Build an object that quacks like ollama.ChatResponse."""
    tcs = []
    for name, args in tool_calls or []:
        tcs.append(SimpleNamespace(function=SimpleNamespace(name=name, arguments=args)))
    message = SimpleNamespace(
        role="assistant",
        content=content,
        thinking=thinking,
        tool_calls=tcs or None,
    )
    return SimpleNamespace(message=message)


class FakeClient:
    """Records every chat() call; returns canned responses in order."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(self, *, model, messages, tools=None, think=None, options=None):
        self.calls.append({"model": model, "messages": messages, "tools": tools, "think": think})
        if not self._responses:
            raise AssertionError("FakeClient ran out of canned responses")
        return self._responses.pop(0)


def _fake_search_returning(payload):
    return lambda query="", **_: {"query": query, "source": "wikipedia", "hits": payload, "error": None}


def test_agent_stops_early_when_model_does_not_call_tools(monkeypatch):
    fake = FakeClient([_make_response(content="Quick direct answer.")])
    monkeypatch.setattr(
        agent_mod, "build_search_tool",
        lambda _src: ({"type": "function", "function": {"name": "search"}}, _fake_search_returning([])),
    )
    result = agent_mod.run(
        "A short paragraph.",
        source="wikipedia",
        model="fake-model",
        host="http://localhost:99999",
        client=fake,
        emit=lambda *_a, **_kw: None,
    )
    assert result["final_answer"] == "Quick direct answer."
    assert len(result["turns"]) == 1
    assert len(fake.calls) == 1
    # Turn 0 must have tools attached
    assert fake.calls[0]["tools"] is not None


def test_agent_runs_full_three_turns_when_model_keeps_calling_tools(monkeypatch):
    responses = [
        _make_response(thinking="planning", tool_calls=[("search", {"query": "subject one"})]),
        _make_response(thinking="more...", tool_calls=[("search", {"query": "subject two"})]),
        _make_response(content="Final synthesized answer."),
    ]
    fake = FakeClient(responses)
    monkeypatch.setattr(
        agent_mod, "build_search_tool",
        lambda _src: ({"type": "function", "function": {"name": "search"}},
                      _fake_search_returning([{"title": "T", "snippet": "S", "url": "https://x"}])),
    )
    result = agent_mod.run(
        "A paragraph with multiple subjects.",
        source="wikipedia",
        model="fake-model",
        host="http://localhost:99999",
        client=fake,
        emit=lambda *_a, **_kw: None,
    )
    assert result["final_answer"] == "Final synthesized answer."
    assert len(result["turns"]) == 3
    # On the final (third) turn the tool MUST be removed so the model is forced to answer
    assert fake.calls[0]["tools"] is not None
    assert fake.calls[1]["tools"] is not None
    assert fake.calls[2]["tools"] is None


def test_agent_executes_tool_calls_and_feeds_results_back(monkeypatch):
    captured_queries = []

    def fake_search(query="", **_):
        captured_queries.append(query)
        return {"query": query, "source": "wikipedia", "hits": [{"title": query, "snippet": "snip", "url": "https://x"}], "error": None}

    monkeypatch.setattr(
        agent_mod, "build_search_tool",
        lambda _src: ({"type": "function", "function": {"name": "search"}}, fake_search),
    )

    responses = [
        _make_response(tool_calls=[("search", {"query": "topic A"}), ("search", {"query": "topic B"})]),
        _make_response(content="Done."),
    ]
    fake = FakeClient(responses)

    result = agent_mod.run(
        "p",
        source="wikipedia",
        model="fake-model",
        host="http://x",
        client=fake,
        emit=lambda *_a, **_kw: None,
    )
    assert captured_queries == ["topic A", "topic B"]
    # The second chat() call should have seen tool result messages appended
    second_messages = fake.calls[1]["messages"]
    tool_msgs = [m for m in second_messages if m.get("role") == "tool"]
    assert len(tool_msgs) == 2
    assert "topic A" in tool_msgs[0]["content"]


def test_strip_special_tokens_converts_pair_to_brackets():
    raw = "Cas9 cuts DNA<SPECIAL_27>Cas9,CRISPR-Cas9<SPECIAL_28> at the target site."
    assert agent_mod._strip_special_tokens(raw) == "Cas9 cuts DNA [Cas9,CRISPR-Cas9] at the target site."


def test_strip_special_tokens_handles_multiple_pairs():
    raw = "A <SPECIAL_27>x<SPECIAL_28> B <SPECIAL_27>y<SPECIAL_28> C"
    assert agent_mod._strip_special_tokens(raw) == "A [x] B [y] C"


def test_strip_special_tokens_strips_unpaired_tags():
    # Defensive: if the model emits an unpaired open or close tag, drop it entirely
    raw = "good <SPECIAL_27>orphan content"
    assert "<SPECIAL_27>" not in agent_mod._strip_special_tokens(raw)
    raw2 = "another <SPECIAL_28> dangling"
    assert "<SPECIAL_28>" not in agent_mod._strip_special_tokens(raw2)


def test_strip_special_tokens_is_applied_to_final_answer(monkeypatch):
    fake = FakeClient([_make_response(content="Answer with citation<SPECIAL_27>Wikipedia<SPECIAL_28>.")])
    monkeypatch.setattr(
        agent_mod, "build_search_tool",
        lambda _src: ({"type": "function", "function": {"name": "search"}}, _fake_search_returning([])),
    )
    result = agent_mod.run(
        "p", source="wikipedia", model="m", host="http://x",
        client=fake, emit=lambda *_a, **_kw: None,
    )
    assert "<SPECIAL_27>" not in result["final_answer"]
    assert "<SPECIAL_28>" not in result["final_answer"]
    assert "[Wikipedia]" in result["final_answer"]


def test_agent_records_elapsed_time_in_transcript(monkeypatch):
    monkeypatch.setattr(
        agent_mod, "build_search_tool",
        lambda _src: ({"type": "function", "function": {"name": "search"}},
                      _fake_search_returning([])),
    )
    fake = FakeClient([_make_response(content="answer")])
    result = agent_mod.run(
        "p", source="wikipedia", model="m", host="http://x",
        client=fake, emit=lambda *_a, **_kw: None,
    )
    # Top-level elapsed in seconds, plus per-turn list
    assert "elapsed_seconds" in result
    assert isinstance(result["elapsed_seconds"], float)
    assert result["elapsed_seconds"] >= 0
    assert "turns" in result and result["turns"]
    assert "elapsed_seconds" in result["turns"][0]
    assert isinstance(result["turns"][0]["elapsed_seconds"], float)


def test_agent_handles_unknown_tool_name_gracefully(monkeypatch):
    monkeypatch.setattr(
        agent_mod, "build_search_tool",
        lambda _src: ({"type": "function", "function": {"name": "search"}},
                      _fake_search_returning([])),
    )
    responses = [
        _make_response(tool_calls=[("not_a_real_tool", {"query": "x"})]),
        _make_response(content="ok"),
    ]
    fake = FakeClient(responses)

    result = agent_mod.run(
        "p", source="wikipedia", model="fake-model", host="http://x",
        client=fake, emit=lambda *_a, **_kw: None,
    )
    # Should not crash, should produce a tool result containing the error
    second_messages = fake.calls[1]["messages"]
    tool_msgs = [m for m in second_messages if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "unknown tool" in tool_msgs[0]["content"].lower() or "error" in tool_msgs[0]["content"].lower()
