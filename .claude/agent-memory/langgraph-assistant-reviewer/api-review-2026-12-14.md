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
- LOW: `resolve_query_context`'s heuristic fallback (condensation LLM failure) does not set `used_mock`. This is deliberate per ADR-009: it rewrites the query and produces no findings.
- LOW: Ollama clients have no request timeout (local only; the run deadline still applies between nodes).
- INFO: `graph.stream` should be wrapped in `contextlib.closing`. The 409 guard is per process (no cross-instance protection on Vercel). Don't add rehype-raw or a custom urlTransform to the report Markdown.
- Test gaps: no test that a worker crash or a 503 releases the slot under cap 1. The delimiter test does not assert per field. One test parses SSE with a string split instead of json.loads.
