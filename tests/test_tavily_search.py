"""Web search tool (app/tools/tavily_search.py)."""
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
