"""Side-by-side comparison of Wikipedia vs Grokipedia for the same queries.

Prints a markdown table. Run before the agent so you know what the LLM sees.

    python scripts/compare_sources.py CRISPR "Jennifer Doudna" "Voyager 1"
"""
from __future__ import annotations

import sys
from textwrap import shorten

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

from parallax import sources


def _fmt_hit(h: dict) -> str:
    return f"**{h['title']}** — {shorten(h['snippet'], 200, placeholder='…')}"


def compare(query: str, limit: int = 3) -> None:
    print(f"\n# Query: `{query}`\n")
    wiki = sources.search_wikipedia(query, limit=limit)
    grok = sources.search_grokipedia(query, limit=limit)

    print(f"## Wikipedia ({len(wiki['hits'])} hits" + (f", error={wiki['error']}" if wiki['error'] else "") + ")\n")
    for h in wiki["hits"]:
        print(f"- {_fmt_hit(h)}\n  <{h['url']}>")
    print()

    print(f"## Grokipedia ({len(grok['hits'])} hits" + (f", error={grok['error']}" if grok['error'] else "") + ")\n")
    for h in grok["hits"]:
        print(f"- {_fmt_hit(h)}\n  <{h['url']}>")
    print()


def main(argv: list[str]) -> int:
    queries = argv[1:] or ["CRISPR-Cas9", "Voyager 1", "Belisarius"]
    for q in queries:
        compare(q)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
