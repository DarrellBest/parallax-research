"""Unit tests for tool.build_search_tool — no network required."""
from parallax import tool as tool_mod


def test_build_search_tool_returns_valid_ollama_spec_for_wikipedia():
    spec, callable_ = tool_mod.build_search_tool("wikipedia")
    assert spec["type"] == "function"
    fn = spec["function"]
    assert fn["name"] == "search"
    # Tool spec must NOT expose source — that's the controlled variable
    params = fn["parameters"]
    assert params["type"] == "object"
    assert "query" in params["properties"]
    assert "source" not in params["properties"]
    assert params["required"] == ["query"]


def test_build_search_tool_dispatches_to_wikipedia_function(monkeypatch):
    captured = {}

    def fake_wiki(query, limit=5):
        captured["called"] = "wikipedia"
        captured["query"] = query
        captured["limit"] = limit
        return {"query": query, "source": "wikipedia", "hits": [], "error": None}

    def fake_grok(query, limit=5):
        captured["called"] = "grokipedia"
        return {"query": query, "source": "grokipedia", "hits": [], "error": None}

    monkeypatch.setattr(tool_mod.sources, "search_wikipedia", fake_wiki)
    monkeypatch.setattr(tool_mod.sources, "search_grokipedia", fake_grok)

    _, callable_ = tool_mod.build_search_tool("wikipedia")
    result = callable_(query="CRISPR")
    assert captured["called"] == "wikipedia"
    assert captured["query"] == "CRISPR"
    assert result["source"] == "wikipedia"


def test_build_search_tool_dispatches_to_grokipedia_function(monkeypatch):
    def fake_wiki(query, limit=5):
        return {"query": query, "source": "wikipedia", "hits": [], "error": None}

    def fake_grok(query, limit=5):
        return {"query": query, "source": "grokipedia", "hits": [{"title": "X", "snippet": "Y", "url": "https://grokipedia.com/page/X"}], "error": None}

    monkeypatch.setattr(tool_mod.sources, "search_wikipedia", fake_wiki)
    monkeypatch.setattr(tool_mod.sources, "search_grokipedia", fake_grok)

    _, callable_ = tool_mod.build_search_tool("grokipedia")
    result = callable_(query="anything")
    assert result["source"] == "grokipedia"
    assert result["hits"][0]["title"] == "X"


def test_build_search_tool_rejects_unknown_source():
    import pytest
    with pytest.raises(ValueError):
        tool_mod.build_search_tool("bing")


def test_build_search_tool_supports_both_source(monkeypatch):
    captured = {}

    def fake_combined(query, limit=5):
        captured["called"] = "both"
        captured["query"] = query
        return {"query": query, "source": "both", "hits": [
            {"title": "T1", "snippet": "S1", "url": "https://en.wikipedia.org/wiki/T1", "source": "wikipedia"},
            {"title": "T2", "snippet": "S2", "url": "https://grokipedia.com/page/T2", "source": "grokipedia"},
        ], "error": None}

    monkeypatch.setattr(tool_mod.sources, "search_combined", fake_combined)
    spec, callable_ = tool_mod.build_search_tool("both")
    assert spec["function"]["name"] == "search"
    result = callable_(query="anything")
    assert captured["called"] == "both"
    assert result["source"] == "both"
    assert {h["source"] for h in result["hits"]} == {"wikipedia", "grokipedia"}
