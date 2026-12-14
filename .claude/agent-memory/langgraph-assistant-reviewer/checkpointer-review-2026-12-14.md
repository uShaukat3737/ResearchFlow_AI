---
name: checkpointer-review-2026-12-14
description: Open LOW/INFO findings from the Vercel-readiness review of the Postgres checkpointer and lazy provider imports
metadata:
  type: project
---

Review of the ADR-007 Postgres checkpointer and the lazy provider-SDK imports (2026-12-14). All HIGH and MEDIUM findings were fixed with tests, except the two documented as trade-offs in ADR-007: the `setup()` migration race on concurrent first cold starts, and checkpoint retention.

Still open, not fixed:
- LOW, pre-existing: `classify_llm_error` in `app/utils/llm_router.py` uses substring matching ("limit", "auth", "429", "401", "403"). Benign errors such as "character limit", "author", or a URL containing 403 can trip `degraded_mode`. Fix by matching on exception type and `status_code` first, then word-boundary regexes.
- INFO: no unit test covers `classify_llm_error` with a real `google.genai.errors.ClientError` for codes 401, 403, 429 and 400 (400 must return None). The agent auth-error tests cover only 403, indirectly.
- INFO: the lazy `sys.modules.get("google.genai.errors")` lookup is correct. It could use `getattr(module, "ClientError", None)` to guard against a partially initialized module.
- INFO: once an HTTP API exists, `thread_id` is the only isolation boundary between users in a shared Postgres database. It must be a server-validated uuid4 (or be bound to an authenticated user), never an arbitrary client-chosen string.
- INFO: PostgresSaver uses libpq pipeline mode. Verify against the production pooler (PgBouncer 1.21 or newer, Neon or Supabase). If problems appear, a direct (non-pooled) URL is safe for `setup()`.

**Why:** these were judged low-risk or out of scope for the deployment-readiness change.
**How to apply:** check these first when reviewing `llm_router.py` or the API entry point.
