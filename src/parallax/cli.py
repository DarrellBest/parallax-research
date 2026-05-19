"""CLI entry point.

Usage:
    parallax --source both "What is CRISPR?"
    python -m parallax --source wikipedia --paragraphs my_questions.txt
    parallax --source grokipedia --model qwen3:latest --host http://192.168.1.50:11434
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

from parallax import __version__, agent

DEFAULT_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("PARALLAX_MODEL", "mistral-medium-3.5-64k-fast:latest")
DEFAULT_PARAGRAPHS = "data/paragraphs.txt"
RUNS_DIR = Path(os.environ.get("PARALLAX_RUNS_DIR", "runs"))


def _slug(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", s).strip("-")


def _load_paragraphs(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip() and not b.strip().startswith("#")]
    return blocks


def _write_transcript(transcript: dict, source: str, model: str, paragraph_idx: int) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    fname = f"{ts}_{source}_{_slug(model)}_p{paragraph_idx}.md"
    path = RUNS_DIR / fname

    lines: list[str] = []
    lines.append(f"# Parallax run — {source} × {model}")
    lines.append(f"_Paragraph #{paragraph_idx}, {ts}, elapsed {transcript.get('elapsed_seconds', 0):.1f}s_\n")
    lines.append("## Input paragraph\n")
    lines.append("> " + transcript["paragraph"].replace("\n", "\n> "))
    lines.append("\n## System prompt\n")
    lines.append("```\n" + transcript["system_prompt"] + "```\n")
    for t in transcript["turns"]:
        elapsed = t.get("elapsed_seconds", 0)
        lines.append(f"## Turn {t['turn']} _( {elapsed:.1f}s )_\n")
        if t["thinking"]:
            lines.append("**Thinking:**\n")
            lines.append("```\n" + t["thinking"].strip() + "\n```\n")
        if t["content"]:
            lines.append("**Content:**\n")
            lines.append(t["content"].strip() + "\n")
        for tc in t["tool_calls"]:
            lines.append(f"**Tool call:** `{tc['name']}({json.dumps(tc['arguments'], ensure_ascii=False)})`\n")
            res = tc["result"]
            err = res.get("error")
            hits = res.get("hits", [])
            if err:
                lines.append(f"_Error:_ `{err}`\n")
            lines.append(f"_{len(hits)} hits returned._\n")
            for h in hits[:5]:
                lines.append(f"- **{h['title']}** — {h['url']}\n  \n  {h['snippet'][:300]}...\n")
    lines.append("\n## Final answer\n")
    lines.append(transcript["final_answer"] or "_(no final answer captured)_")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _run_inline_query(args, query: str) -> int:
    """Run a single ad-hoc query passed on the command line."""
    print(f"=== Parallax v{__version__} ===")
    print(f"  source : {args.source}")
    print(f"  model  : {args.model}")
    print(f"  host   : {args.host}")
    print()
    print(f"{'=' * 60}\nQUERY: {query[:200]}{'…' if len(query) > 200 else ''}\n{'=' * 60}")
    transcript = agent.run(
        query, source=args.source, model=args.model,
        host=args.host, max_turns=args.max_turns,
    )
    path = _write_transcript(transcript, args.source, args.model, 0)
    print(f"\n📄 Transcript: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="parallax",
        description="Dual-source agentic research over Wikipedia and Grokipedia via local Ollama.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--source", required=True, choices=["wikipedia", "grokipedia", "both"],
        help="Which encyclopedia to query. `both` searches Wikipedia and Grokipedia in parallel and labels each hit.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help=f"Ollama model tag. Default: {DEFAULT_MODEL} (override with $PARALLAX_MODEL)")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help=f"Ollama base URL. Default: {DEFAULT_HOST} (override with $OLLAMA_HOST)")
    parser.add_argument("--paragraphs", default=DEFAULT_PARAGRAPHS, type=Path,
                        help="File of blank-line-separated paragraphs to process. Default: data/paragraphs.txt")
    parser.add_argument("--max-turns", type=int, default=3,
                        help="Hard cap on agent loop turns. Default: 3")
    parser.add_argument("--only", type=int, help="Run only paragraph N (0-indexed) from --paragraphs file")
    parser.add_argument("query", nargs="?",
                        help="Optional inline query. If provided, --paragraphs is ignored.")
    args = parser.parse_args(argv)

    if args.query:
        return _run_inline_query(args, args.query)

    if not args.paragraphs.exists():
        print(f"ERROR: paragraphs file not found: {args.paragraphs}", file=sys.stderr)
        print(f"       Provide an inline query or create the file. See README for format.", file=sys.stderr)
        return 2

    paragraphs = _load_paragraphs(args.paragraphs)
    if args.only is not None:
        paragraphs = [paragraphs[args.only]]

    print(f"=== Parallax v{__version__} ===")
    print(f"  source : {args.source}")
    print(f"  model  : {args.model}")
    print(f"  host   : {args.host}")
    print(f"  N pars : {len(paragraphs)}")
    print(f"  turns  : {args.max_turns}")
    print()

    for i, paragraph in enumerate(paragraphs):
        idx = args.only if args.only is not None else i
        print(f"\n{'=' * 60}\nPARAGRAPH {idx}: {paragraph[:120]}{'…' if len(paragraph) > 120 else ''}\n{'=' * 60}")
        transcript = agent.run(
            paragraph, source=args.source, model=args.model,
            host=args.host, max_turns=args.max_turns,
        )
        path = _write_transcript(transcript, args.source, args.model, idx)
        print(f"\n📄 Transcript: {path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
