"""Web search tool (app/tools/tavily_search.py)."""
import pytest

from app.tools import tavily_search


class _RecordingTavilyClient:
    calls = []

    def __init__(self, api_key):
        self.api_key = api_key

    def search(self, **kwargs):
        _RecordingTavilyClient.calls.append(kwargs)
        return {"results": [{"title": "Live", "url": "https://live.example.com", "content": "live data"}]}


def test_search_requests_are_bounded_by_a_timeout(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-real")
    monkeypatch.setattr(tavily_search, "TavilyClient", _RecordingTavilyClient)
    _RecordingTavilyClient.calls = []

    tavily_search.exec_tavily_search("Microsoft earnings")

    assert _RecordingTavilyClient.calls[0]["timeout"] == tavily_search.TAVILY_TIMEOUT_SECONDS


class _FailingTavilyClient(_RecordingTavilyClient):
    def search(self, **kwargs):
        raise ConnectionError("tavily unreachable")


class _EmptyTavilyClient(_RecordingTavilyClient):
    def search(self, **kwargs):
        return {"results": []}



@pytest.mark.parametrize("client_class", [_FailingTavilyClient, _EmptyTavilyClient])
def test_search_fallback_results_are_flagged_as_mock(monkeypatch, client_class):
    """ADR-009: canned results after a failed or empty search must be detectable."""
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-real")
    monkeypatch.setattr(tavily_search, "TavilyClient", client_class)

    results = tavily_search.exec_tavily_search("Microsoft earnings")

    assert results and all(r[tavily_search.MOCK_RESULT_FLAG] for r in results)


def test_live_search_results_are_not_flagged(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-real")
    monkeypatch.setattr(tavily_search, "TavilyClient", _RecordingTavilyClient)

    results = tavily_search.exec_tavily_search("Microsoft earnings")

    assert results == [{"title": "Live", "url": "https://live.example.com", "content": "live data"}]
