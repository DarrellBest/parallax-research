"""Smoke tests for sources.search_wikipedia and sources.search_grokipedia.

These hit the real APIs. Network required. Run with `pytest -m network`.
"""
import pytest

from parallax import sources


pytestmark = pytest.mark.network


def _assert_search_result_shape(result, *, expected_source: str, expected_query: str):
    assert isinstance(result, dict)
    assert result["query"] == expected_query
    assert result["source"] == expected_source
    assert isinstance(result["hits"], list)
    assert "error" in result  # always present, None on success
    for hit in result["hits"]:
        assert isinstance(hit["title"], str) and hit["title"]
        assert isinstance(hit["snippet"], str)
        assert isinstance(hit["url"], str) and hit["url"].startswith("http")


def test_search_wikipedia_returns_hits_for_real_query():
    result = sources.search_wikipedia("CRISPR", limit=3)
    _assert_search_result_shape(result, expected_source="wikipedia", expected_query="CRISPR")
    assert result["error"] is None
    assert len(result["hits"]) >= 1
    # First hit should clearly be related to CRISPR
    assert "CRISPR" in result["hits"][0]["title"].upper() or "CRISPR" in result["hits"][0]["snippet"].upper()


def test_search_wikipedia_respects_limit():
    result = sources.search_wikipedia("biology", limit=2)
    assert len(result["hits"]) <= 2


def test_search_wikipedia_empty_query_returns_empty_hits():
    result = sources.search_wikipedia("", limit=3)
    _assert_search_result_shape(result, expected_source="wikipedia", expected_query="")
    assert result["hits"] == []


def test_search_grokipedia_returns_hits_for_real_query():
    result = sources.search_grokipedia("CRISPR", limit=3)
    _assert_search_result_shape(result, expected_source="grokipedia", expected_query="CRISPR")
    assert result["error"] is None
    assert len(result["hits"]) >= 1


def test_search_grokipedia_respects_limit():
    result = sources.search_grokipedia("biology", limit=2)
    assert len(result["hits"]) <= 2


def test_search_grokipedia_fetches_full_page_content_for_top_hits():
    # With with_content=True (default), the top hits should have rich snippets,
    # not just the short search-result snippet.
    result = sources.search_grokipedia("CRISPR", limit=3, with_content=True)
    assert result["error"] is None
    assert len(result["hits"]) >= 1
    # Top hit should have a substantially longer snippet than search alone gives.
    top_snippet = result["hits"][0]["snippet"]
    assert len(top_snippet) >= 500, f"expected >=500 char snippet, got {len(top_snippet)}: {top_snippet[:200]!r}"


def test_search_grokipedia_with_content_false_returns_short_snippets():
    result = sources.search_grokipedia("CRISPR", limit=3, with_content=False)
    assert result["error"] is None
    # Without content fetch, snippets are whatever search returned (short).
    # This documents that the default (with_content=True) is the behavior we want.
    assert all(len(h["snippet"]) < 500 for h in result["hits"])


def test_search_combined_returns_hits_from_both_sources():
    result = sources.search_combined("CRISPR", limit=4)
    assert result["query"] == "CRISPR"
    assert result["source"] == "both"
    assert result["error"] is None
    assert len(result["hits"]) >= 2
    seen_sources = {h["source"] for h in result["hits"]}
    assert seen_sources == {"wikipedia", "grokipedia"}, f"got {seen_sources}"


def test_search_combined_hits_are_interleaved():
    # First hit should be from one source, second from the other (alternating).
    result = sources.search_combined("CRISPR", limit=4)
    assert result["hits"][0]["source"] != result["hits"][1]["source"]


def test_search_combined_each_hit_has_required_fields():
    result = sources.search_combined("biology", limit=2)
    for h in result["hits"]:
        assert isinstance(h["title"], str) and h["title"]
        assert isinstance(h["snippet"], str)
        assert h["url"].startswith("http")
        assert h["source"] in ("wikipedia", "grokipedia")
