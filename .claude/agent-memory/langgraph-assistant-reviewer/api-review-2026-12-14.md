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

Open, by severity:
- HIGH (user decision): `/api/research` has no auth or rate limit. README tells deployers to add Vercel WAF rate limiting or Deployment Protection.
- MEDIUM: agents fall back to mock on generic LLM exceptions without a `used_mock` state signal, so the result can name a provider whose output was mocked. Needs a state field + ADR.
- LOW: result is emitted before `finish_run`, so an instant follow-up can get a spurious 409. Fix: release (idempotently) before the final emit.
- LOW: synthesis_agent doubles `{`/`}` in `.format` arguments, so literal braces reach the model doubled. Needs a RED test for `{a}` preserved.
- LOW: `llm_router` query-condensation f-string interpolates raw transcript text, unescaped (the one site ADR-008 does not cover). The f-string nested join also needs Python 3.12+.
- INFO: `graph.stream` should be wrapped in `contextlib.closing`. The 409 guard is per process (no cross-instance protection on Vercel). Don't add rehype-raw or a custom urlTransform to the report Markdown.
- INFO: `_RunStreamResponse`'s finally path is exercised only indirectly. Its test closes the stream directly, not via a real ASGI disconnect.
- Test gaps: no test that a worker crash or a 503 releases the slot under cap 1. The delimiter test does not assert per field. One test parses SSE with a string split instead of json.loads.
