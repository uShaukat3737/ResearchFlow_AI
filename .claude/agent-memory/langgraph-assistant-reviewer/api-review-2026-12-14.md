---
name: api-review-2026-12-14
description: Open items from the two web API reviews (app/server, ADR-008) on 2026-12-14, with what was fixed
metadata:
  type: project
---

Fixed with tests:
- uuid4-only ids, 409 per-thread guard, 429 cap, result from the run's own updates, http(s)-only source URLs, prompt delimiter escaping (ADR-008).
- Slot leak when the worker fails to start.
- Pre-stream disconnect now cancels the run (`_RunStream` + `_RunStreamResponse`).
- Untitled source fallback title.
- Follow-up round:
  - `used_mock` signal (ADR-009), including canned search results; shown as a warning in the web UI.
  - LLM and Tavily timeouts, plus the RUN_DEADLINE_SECONDS run budget.
  - Release before the result event.
  - Brace doubling removed.
  - Condensation transcript delimited and escaped (ADR-008 addendum).
  - Real uvicorn disconnect test, plus disconnect listening under ASGI spec 2.4.

Open, by severity:
- HIGH (user decision): `/api/research` has no auth or rate limit. README tells deployers to add Vercel WAF rate limiting or Deployment Protection.
- Third round, fixed:
  - The deadline is checked only before a node starts, so it no longer discards a finished report.
  - SDK retries are off (Retry-After sleeps escaped the budget); the deadline is 200s and the budget invariant is tested against vercel.json.
  - The condensation heuristic sets used_mock.
  - used_mock resets on clarification turns.
  - tavily-python>=0.6.0 (first release with a search timeout).
  - The disconnect tests wait on events, not sleeps.
- LOW: Ollama clients have no request timeout (local only; the run deadline still applies between nodes).
- LOW: `_RunStreamResponse` bypasses `StreamingResponse.__call__`, so a `background=` task would never run (none is passed today). A non-OSError from `send` surfaces as an ExceptionGroup.
- LOW: the 45s synthesis timeout may cut off a slow but healthy long report. With no retries, it falls back to a flagged mock report. Tune it from observed latencies.
- LOW: `classify_llm_error` substring matching ("limit", "auth", "429" in any message or request id) can misclassify. Match on exception type or status code first.
- LOW: the httpx timeout is per read, not wall-clock, so a slow-drip response is not bounded by it.
- INFO: `graph.stream` should be wrapped in `contextlib.closing`. The 409 guard is per process (no cross-instance protection on Vercel). Don't add rehype-raw or a custom urlTransform to the report Markdown.
- Test gaps: no test that a worker crash or a 503 releases the slot under cap 1. The delimiter test does not assert per field. One test parses SSE with a string split instead of json.loads.
