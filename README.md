# Parallax

**Dual-source agentic research over Wikipedia and Grokipedia, powered by a local LLM via [Ollama](https://ollama.com/).**

Parallax lets a local tool-calling language model decide what to look up, chain searches together, and synthesize a cited answer — all without sending your queries to a cloud API. Same question, two encyclopedia perspectives, one synthesis.

The name comes from astronomy: *parallax* is the apparent shift of an object when viewed from two different positions. Parallax-the-tool views every query from two sources at once, so the model can corroborate, contrast, and triangulate.

---

## Why bother?

If you already have an Ollama model running locally:

- **No cloud API costs**, no data leaving your machine.
- **Tool-calling agent loop** — the model picks the queries, parses the results, and decides whether it needs to dig deeper.
- **Two perspectives by default** — Wikipedia gives you the consensus account, Grokipedia gives you a different editorial angle. Comparing them is part of the answer.
- **Auditable transcripts** — every run writes a Markdown file with the input, every tool call, every result, the model's thinking trace, and the final answer.

## What it actually looks like

```
$ parallax --source both "How did the Plague of Justinian affect Belisarius' reconquest?"
=== Parallax v0.1.0 ===
  source : both
  model  : mistral-medium-3.5-64k-fast:latest
  host   : http://localhost:11434

── turn 0/2 (tools=ON) ──
  ⏱  turn 0 took 4.1s
  → search({"query": "Belisarius Byzantine general"})
    ← 6 hits
  → search({"query": "Plague of Justinian"})
    ← 6 hits
  → search({"query": "Procopius Wars"})
    ← 6 hits
  → search({"query": "Byzantine reconquest of North Africa and Italy 6th century"})
    ← 6 hits

── turn 1/2 (tools=ON) ──
The Plague of Justinian (541–549 CE, with recurring waves until ~750 CE) had a
profoundly disruptive impact on Justinian I's reconquest campaigns under
Belisarius, primarily by depopulating key regions, crippling military
manpower, and straining imperial resources at a critical juncture.
[... synthesized answer continues ...]

⏱  total elapsed: 91.6s
📄 Transcript: runs/20260519T122513_both_mistral-medium-3.5-64k-fast-latest_p0.md
```

Full example transcripts live in [`examples/`](examples/). They include the input, every tool call with snippets, the model's reasoning, and the final answer.

---

## Install

### 1. Prerequisites

- **Python 3.11+**
- **Ollama** running locally (or reachable on your network), with at least one tool-calling capable model installed. See [https://ollama.com/library](https://ollama.com/library). Tested with:
  - `mistral-medium-3.5-64k-fast` (recommended default — fast, no thinking trace)
  - `mistral-medium-3.5-64k` (thinking variant — slower, more transparent reasoning)
  - `qwen3:latest` and other tool-calling models should also work

### 2. Clone and install

```bash
git clone https://github.com/DarrellBest/parallax-research.git
cd parallax-research

python -m venv .venv
# Linux/macOS:  source .venv/bin/activate
# Windows PS:   .venv\Scripts\Activate.ps1

pip install -e .
```

That installs the `parallax` console command and all dependencies (`ollama`, `wikipedia`, `grokipedia-api`, `beautifulsoup4`, `requests`).

### 3. Verify

```bash
parallax --version
parallax --source both "Who was Carl Sagan?"
```

If your Ollama is not on `localhost:11434`, set `OLLAMA_HOST` or pass `--host`:

```bash
export OLLAMA_HOST=http://192.168.1.50:11434
parallax --source both "Who was Carl Sagan?"
```

---

## Usage

### One-shot query
```bash
parallax --source both "What is the BCL11A enhancer?"
parallax --source wikipedia --model qwen3:latest "Explain the Bayer process"
```

### Batch mode (process a file of paragraphs)
```bash
# data/paragraphs.txt has blank-line-separated questions/paragraphs
parallax --source both --paragraphs data/paragraphs.txt
parallax --source both --paragraphs data/paragraphs.txt --only 2   # just paragraph #2
```

### The three source modes

| `--source` | What happens | When to use |
|---|---|---|
| `wikipedia` | Each `search()` call hits Wikipedia only | You trust the standard encyclopedia consensus and want minimum context overhead |
| `grokipedia` | Each `search()` call hits Grokipedia, fetching the full article body for the top 3 hits | You want Grokipedia's editorial perspective (often more politically/culturally angled than Wikipedia) |
| `both` | Each `search()` call hits **both** in parallel; each returned hit is labeled with its `source` field; the model is told to corroborate, contrast, and prefer the richer source | Most rigorous — best for research where you want cross-source verification |

### CLI flags

```
parallax --source {wikipedia,grokipedia,both}
         [--model MODEL]              # default: mistral-medium-3.5-64k-fast:latest
         [--host HOST]                # default: http://localhost:11434
         [--paragraphs PATH]          # default: data/paragraphs.txt
         [--max-turns N]              # default: 3
         [--only INDEX]               # run only Nth paragraph from file
         [QUERY]                      # optional inline query
```

### Environment variables

- `OLLAMA_HOST` — Ollama base URL. Defaults to `http://localhost:11434`.
- `PARALLAX_MODEL` — Default model tag (overridable per-invocation with `--model`).
- `PARALLAX_RUNS_DIR` — Where to write transcripts. Defaults to `./runs/`.

---

## How it works

### The 3-turn loop

```
turn 0:  send question + tool to LLM → LLM may emit tool_calls → run them
turn 1:  feed results back → LLM may emit more tool_calls → run them
turn 2:  tools are REMOVED from the request → LLM must answer with what it has
```

If the LLM doesn't emit tool calls on turn 0 or turn 1, the loop exits early with that response. The hard cap exists to bound latency and cost — you can raise it with `--max-turns`.

### The `search()` tool

The LLM only ever sees one tool: `search(query: string)`. The source is bound at process startup (set by `--source`), not chosen per-call by the model. This is intentional: it lets you run controlled comparisons (`--source wikipedia` vs `--source grokipedia` vs `--source both` on the same prompts) without the model's source preference acting as a confound.

In `both` mode, the same `search()` call fans out to both Wikipedia and Grokipedia in parallel and interleaves the results, with each hit carrying a `source` field for the model to use in its citations.

### Architecture

```
src/parallax/
  sources.py      Wikipedia + Grokipedia wrappers → uniform {query, source, hits, error}
                  Grokipedia hits are enriched by scraping the full article body
                  (the official get_page API is currently 404'ing)
  tool.py         build_search_tool(source) → (Ollama tool spec, bound callable)
  agent.py        the 3-turn loop, transcript building, special-token stripping
  cli.py          argparse, env vars, transcript-to-Markdown writer
```

24 unit and integration tests under `tests/`. Run them with `pytest`.

---

## Examples

Look at [`examples/`](examples/) for three real run transcripts:

- [`examples/wikipedia_belisarius.md`](examples/wikipedia_belisarius.md) — single-source Wikipedia run on a history question
- [`examples/grokipedia_belisarius.md`](examples/grokipedia_belisarius.md) — same question, Grokipedia source (good for direct comparison)
- [`examples/both-fast_apollo17.md`](examples/both-fast_apollo17.md) — `--source both` with the fast model variant on a dense multi-subject question (Apollo 17 lunar geology)

---

## Limitations and gotchas

- **Grokipedia's official `get_page` API is broken** (HTTP 404 as of writing). Parallax works around it by fetching the public HTML page and extracting the article body. If Grokipedia changes their HTML structure this will need to be revisited.
- **Wikipedia's API rate-limits User-Agents** that don't include a contact URL. Parallax sets a compliant UA, but if you run many parallel processes you may still get throttled.
- **The 3-turn cap is intentional** but you can blow past it with `--max-turns 5` for harder questions. Cost scales linearly.
- **The fast model variant does not emit a `<think>` trace**. You lose visibility into the model's reasoning but get ~6× speedup on synthesis-heavy turns. The recommended default trades transparency for usability; switch to `mistral-medium-3.5-64k:latest` (without `-fast`) if you want the trace.
- **No streaming yet.** Each turn returns when the model finishes that turn. Adding streaming is a reasonable next contribution.

---

## Contributing

PRs welcome. Please:

1. Open an issue first for non-trivial changes.
2. Keep the test suite green (`pytest` — see `tests/`).
3. Network-dependent tests are marked `@pytest.mark.network` — they hit real Wikipedia/Grokipedia. Skip with `pytest -m "not network"`.

---

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) for full text.

This means: you can use, modify, and redistribute Parallax, **but derivative works must also be open-sourced under GPL**. If that doesn't fit your use case, file an issue and we can talk.
