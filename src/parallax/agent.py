"""The 3-turn agentic research loop.

Loop semantics (max_turns=3 by default):
    turn 0:  tools attached, model may emit tool_calls.
    turn 1:  tools attached, model may emit tool_calls.
    turn 2:  tools REMOVED — model is forced to produce a final answer.

If at any turn before the last the model emits no tool_calls, we exit early
with that message as the final answer.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Iterable

import ollama

# Mistral-medium-3.5 emits citations as `<SPECIAL_27>cited sources<SPECIAL_28>`
# but Ollama doesn't render them. Convert paired tokens to `[...]` brackets and
# strip any orphaned tags defensively.
_SPECIAL_PAIR_RE = re.compile(r"<SPECIAL_27>([^<]*)<SPECIAL_28>")
_SPECIAL_ORPHAN_RE = re.compile(r"<SPECIAL_2[78]>")


def _strip_special_tokens(text: str) -> str:
    text = _SPECIAL_PAIR_RE.sub(r" [\1]", text)
    text = _SPECIAL_ORPHAN_RE.sub("", text)
    # Collapse the double-space that may result from " [..." substitution after existing whitespace
    return re.sub(r" {2,}", " ", text)

from parallax.tool import build_search_tool

# System prompt: shapes the model's behavior across the whole loop.
# Tunable but kept generic enough to work for any source/paragraph.
SYSTEM_PROMPT_TEMPLATE = """\
You are a research assistant. The user will give you a paragraph of text. \
Your job is to:

1. Identify the key subjects, names, concepts, or claims in the paragraph that you should look up.
2. Use the `search` tool to look them up in {source_phrase}. Each tool call should target ONE focused subject \
or short phrase. You may make multiple parallel tool calls per turn.
3. Read the snippets that come back. If something else needs verification or expansion, \
call `search` again in the next turn.
4. When you have enough information to answer comprehensively, write your final answer in plain prose.

CONSTRAINTS:
- You have a STRICT budget of {max_turns} turns of tool calling. Turn {final_turn} will NOT \
have the tool available — at that point you must answer with whatever you have.
- Be efficient: pick the most important subjects first. Don't waste a turn on something trivial.
- Cite which source({citation_target}) hits you used in the final answer.{both_note}
"""


def _system_prompt(source: str, max_turns: int, final_turn: int) -> str:
    if source == "both":
        return SYSTEM_PROMPT_TEMPLATE.format(
            source_phrase="BOTH Wikipedia and Grokipedia in parallel",
            citation_target="Wikipedia or Grokipedia",
            max_turns=max_turns, final_turn=final_turn,
            both_note=(
                "\n- Each returned hit has a `source` field ('wikipedia' or 'grokipedia'). "
                "When the two sources disagree, note the disagreement explicitly; when they "
                "corroborate, prefer the richer of the two snippets."
            ),
        )
    return SYSTEM_PROMPT_TEMPLATE.format(
        source_phrase=source,
        citation_target=source,
        max_turns=max_turns, final_turn=final_turn,
        both_note="",
    )


def _format_tool_result(name: str, payload: dict[str, Any]) -> str:
    """Render a tool result for the model. Keep it compact: JSON is fine, the
    snippet shape is already trimmed by sources.py.
    """
    return json.dumps({"tool": name, "result": payload}, ensure_ascii=False)


def _default_emit(kind: str, data: Any) -> None:
    """Default console printer. CLI overrides this."""
    if kind == "status":
        print(data, flush=True)
    elif kind == "thinking" and data:
        print(f"  💭 {data}", flush=True)
    elif kind == "content" and data:
        print(data, flush=True)


def run(
    paragraph: str,
    *,
    source: str,
    model: str,
    host: str,
    max_turns: int = 3,
    client: Any | None = None,
    emit: Callable[[str, Any], None] | None = None,
) -> dict[str, Any]:
    """Run one research session on one paragraph. Returns a transcript dict."""
    if emit is None:
        emit = _default_emit
    if client is None:
        client = ollama.Client(host=host)

    tool_spec, search_fn = build_search_tool(source)  # type: ignore[arg-type]

    final_turn = max_turns - 1
    system_prompt = _system_prompt(source, max_turns, final_turn)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": paragraph},
    ]

    turns: list[dict[str, Any]] = []
    final_answer = ""
    t_start = time.monotonic()

    for turn_idx in range(max_turns):
        is_final = turn_idx == final_turn
        tools_arg = None if is_final else [tool_spec]

        emit("status", f"\n── turn {turn_idx}/{max_turns - 1} "
                       f"({'tools=ON' if not is_final else 'tools=OFF — must answer'}) ──")

        t_turn_start = time.monotonic()
        response = client.chat(
            model=model,
            messages=messages,
            tools=tools_arg,
            think=True,
            options={"temperature": 0.4},
        )
        turn_elapsed = time.monotonic() - t_turn_start
        msg = response.message
        thinking = _strip_special_tokens(getattr(msg, "thinking", "") or "")
        content = _strip_special_tokens(getattr(msg, "content", "") or "")
        tool_calls = getattr(msg, "tool_calls", None) or []

        emit("thinking", thinking)
        if content:
            emit("content", content)

        turn_record: dict[str, Any] = {
            "turn": turn_idx,
            "elapsed_seconds": float(turn_elapsed),
            "thinking": thinking,
            "content": content,
            "tool_calls": [],
        }
        emit("status", f"  ⏱  turn {turn_idx} took {turn_elapsed:.1f}s")

        # Append the assistant message to history.
        # Reproduce the assistant message dict that ollama would have wanted.
        asst_msg: dict[str, Any] = {"role": "assistant", "content": content}
        if tool_calls:
            asst_msg["tool_calls"] = [
                {
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    }
                }
                for tc in tool_calls
            ]
        messages.append(asst_msg)

        if not tool_calls:
            final_answer = content
            turns.append(turn_record)
            break

        # Execute every tool call and feed results back.
        for tc in tool_calls:
            name = tc.function.name
            args = tc.function.arguments or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"query": args}
            emit("status", f"  → {name}({json.dumps(args, ensure_ascii=False)})")

            if name != "search":
                payload = {"error": f"unknown tool: {name!r}"}
            else:
                payload = search_fn(**args)
                n_hits = len(payload.get("hits", []))
                err = payload.get("error")
                emit("status", f"    ← {n_hits} hits" + (f" (error: {err})" if err else ""))

            tool_result_str = _format_tool_result(name, payload)
            messages.append({"role": "tool", "content": tool_result_str})
            turn_record["tool_calls"].append({
                "name": name,
                "arguments": args,
                "result": payload,
            })

        turns.append(turn_record)

        # If we just executed the last turn that had tools, the next loop
        # iteration runs with tools_arg=None and the model gives final answer.
        # We continue the loop; that final response is captured next iteration.

    else:
        # Loop completed all max_turns without break — final answer is from
        # the last turn (the no-tools turn).
        if turns:
            final_answer = turns[-1]["content"] or final_answer

    elapsed = time.monotonic() - t_start
    emit("status", f"\n⏱  total elapsed: {elapsed:.1f}s")
    return {
        "paragraph": paragraph,
        "source": source,
        "model": model,
        "host": host,
        "max_turns": max_turns,
        "system_prompt": system_prompt,
        "turns": turns,
        "final_answer": final_answer,
        "elapsed_seconds": float(elapsed),
    }
