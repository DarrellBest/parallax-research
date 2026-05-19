"""Build an Ollama tool spec + bound Python callable for one fixed source.

The LLM only ever sees `search(query)`. The source is bound at construction
time — this is the "controlled variable" of the experiment.
"""
from __future__ import annotations

from typing import Any, Callable, Literal

from parallax import sources

Source = Literal["wikipedia", "grokipedia", "both"]


def build_search_tool(source: Source) -> tuple[dict[str, Any], Callable[..., dict[str, Any]]]:
    if source == "wikipedia":
        impl = sources.search_wikipedia
        desc_target = "the Wikipedia encyclopedia"
    elif source == "grokipedia":
        impl = sources.search_grokipedia
        desc_target = "the Grokipedia encyclopedia"
    elif source == "both":
        impl = sources.search_combined
        desc_target = "BOTH Wikipedia and Grokipedia in parallel, returning hits from each (each hit is labeled with its `source` field)"
    else:
        raise ValueError(f"unknown source: {source!r}")

    spec = {
        "type": "function",
        "function": {
            "name": "search",
            "description": (
                f"Search {desc_target} for a single subject or query "
                "string. Returns a list of hits with title, snippet, and URL. "
                "Use this to look up facts, definitions, people, places, events, "
                "or concepts mentioned in the user's text."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The single subject or short phrase to look up. Keep it focused — one concept at a time.",
                    },
                },
                "required": ["query"],
            },
        },
    }

    def bound_search(query: str = "", **_ignored: Any) -> dict[str, Any]:
        return impl(query=query)

    return spec, bound_search
