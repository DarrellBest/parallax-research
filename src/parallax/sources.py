"""Source adapters.

Each search function returns a uniform dict so the agent + tool layer never
sees source-specific quirks. Network errors surface as `error: <msg>` with an
empty hits list; we never raise into the agent.

Schema:
    {
        "query":  str,                # the query that was sent
        "source": "wikipedia" | "grokipedia",
        "hits":   list[{"title": str, "snippet": str, "url": str}],
        "error":  str | None,         # always present; None on success
    }
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests
import wikipedia
from bs4 import BeautifulSoup
from grokipedia_api import GrokipediaClient, GrokipediaError

# How many sentences of Wikipedia summary to include per hit. This is the spot
# where snippet richness vs context-window-bloat is traded off — it's small
# enough to safely tune.
_WIKIPEDIA_SUMMARY_SENTENCES = 3
# How many of the top Grokipedia hits to enrich with full page content.
# Fetching is parallel so the fixed cost is one round-trip + parse time.
_GROKIPEDIA_FETCH_TOP_N = 3
_GROKIPEDIA_MAX_CONTENT_CHARS = 2000
_GROKIPEDIA_MIN_LINE_LEN = 80  # filter UI/avatar noise from article body
# Wikimedia's UA policy requires a contact URL/email; vague UAs get 429'd
# before they even hit the rate limit.
_WIKIPEDIA_USER_AGENT = "GrokSearch/0.1 (https://github.com/local/groksearch; research agent)"
wikipedia.set_user_agent(_WIKIPEDIA_USER_AGENT)
wikipedia.set_rate_limiting(True)


def _empty(query: str, source: str, error: str | None = None) -> dict[str, Any]:
    return {"query": query, "source": source, "hits": [], "error": error}


def search_wikipedia(query: str, limit: int = 5) -> dict[str, Any]:
    if not query.strip():
        return _empty(query, "wikipedia")

    try:
        titles = wikipedia.search(query, results=limit)
    except Exception as exc:  # network / parser
        return _empty(query, "wikipedia", error=f"{type(exc).__name__}: {exc}")

    hits = []
    for title in titles[:limit]:
        snippet = ""
        url = f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"
        try:
            snippet = wikipedia.summary(
                title,
                sentences=_WIKIPEDIA_SUMMARY_SENTENCES,
                auto_suggest=False,
            )
        except wikipedia.DisambiguationError as exc:
            snippet = f"(Disambiguation) Options: {', '.join(exc.options[:5])}"
        except wikipedia.PageError:
            # Title from search but page missing → skip
            continue
        except Exception as exc:
            snippet = f"(Could not load summary: {type(exc).__name__})"
        hits.append({"title": title, "snippet": snippet, "url": url})

    return {"query": query, "source": "wikipedia", "hits": hits, "error": None}


def _fetch_grokipedia_article_text(slug: str, max_chars: int = _GROKIPEDIA_MAX_CONTENT_CHARS) -> str | None:
    """Fetch a Grokipedia page and return the article body text.

    The official `get_page` API is currently 404'ing (endpoint moved), so we
    fetch the public HTML page and extract the `<article>` text. Filtering
    short lines drops the UI/avatar/citation-number noise.
    """
    url = f"https://grokipedia.com/page/{slug}"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "GrokSearch/0.1 (research)"},
            timeout=15,
        )
        if resp.status_code != 200:
            return None
        soup = BeautifulSoup(resp.text, "html.parser")
        article = soup.find("article")
        if not article:
            return None
        text = article.get_text("\n", strip=True)
        lines = [l for l in text.split("\n") if len(l) >= _GROKIPEDIA_MIN_LINE_LEN]
        if not lines:
            return None
        body = " ".join(lines)
        return body[:max_chars]
    except Exception:
        return None


def search_combined(query: str, limit: int = 5) -> dict[str, Any]:
    """Run Wikipedia and Grokipedia in parallel, interleave the hits, label provenance.

    Each source returns up to ceil(limit/2) hits, so the merged total is
    roughly `limit` (with a tolerance of +1 when limit is odd). Each hit
    carries a `source` field so the LLM can cite by origin.
    """
    if not query.strip():
        return {"query": query, "source": "both", "hits": [], "error": None}

    per_source = (limit + 1) // 2
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_wiki = pool.submit(search_wikipedia, query, per_source)
        f_grok = pool.submit(search_grokipedia, query, per_source)
        wiki = f_wiki.result()
        grok = f_grok.result()

    wiki_hits = [{**h, "source": "wikipedia"} for h in wiki["hits"]]
    grok_hits = [{**h, "source": "grokipedia"} for h in grok["hits"]]

    # Interleave: wiki[0], grok[0], wiki[1], grok[1], ...
    merged: list[dict[str, Any]] = []
    for pair in zip(wiki_hits, grok_hits):
        merged.extend(pair)
    # Append any leftovers (when one source has more)
    longer = wiki_hits if len(wiki_hits) > len(grok_hits) else grok_hits
    merged.extend(longer[min(len(wiki_hits), len(grok_hits)):])

    errors = [e for e in (wiki.get("error"), grok.get("error")) if e]
    return {
        "query": query,
        "source": "both",
        "hits": merged,
        "error": "; ".join(errors) if errors else None,
    }


def search_grokipedia(query: str, limit: int = 5, with_content: bool = True) -> dict[str, Any]:
    if not query.strip():
        return _empty(query, "grokipedia")

    client = GrokipediaClient()
    try:
        results = client.search_pages(query, limit=limit)
    except GrokipediaError as exc:
        client.close()
        return _empty(query, "grokipedia", error=f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        client.close()
        return _empty(query, "grokipedia", error=f"{type(exc).__name__}: {exc}")
    finally:
        try:
            client.close()
        except Exception:
            pass

    hits = []
    for r in results[:limit]:
        slug = r.get("slug", "")
        title = r.get("title") or slug or "(untitled)"
        snippet = (r.get("snippet") or "").strip()
        url = f"https://grokipedia.com/page/{slug}" if slug else "https://grokipedia.com"
        hits.append({"title": title, "snippet": snippet, "url": url, "_slug": slug})

    if with_content and hits:
        top = hits[: _GROKIPEDIA_FETCH_TOP_N]
        with ThreadPoolExecutor(max_workers=len(top)) as pool:
            futures = {pool.submit(_fetch_grokipedia_article_text, h["_slug"]): h for h in top if h["_slug"]}
            for fut, hit in futures.items():
                body = fut.result()
                if body:
                    hit["snippet"] = body  # replace short snippet with rich article text

    # Drop internal _slug before returning
    for h in hits:
        h.pop("_slug", None)

    return {"query": query, "source": "grokipedia", "hits": hits, "error": None}
