# ADR-007: Durable Postgres Checkpointer for Serverless Deployment

**Date:** 2026-12-14
**Status:** Accepted
**Decider:** Claude Code session — Vercel deployment readiness

## Context

`app/memory/checkpoint.py` returned a `MemorySaver`, so all graph state, keyed by `thread_id`, lived in process memory. That works for the CLI and Streamlit, where one long-lived process serves the whole session.

On Vercel, the graph runs inside serverless function instances. Consecutive requests from one user can be served by different instances, and an instance can be recycled between requests. The clarification flow relies on checkpointed state surviving across requests: `clarity_agent` routes to `END` with `needs_clarification`, and the user's answer arrives in a *later* request on the same `thread_id`. With `MemorySaver`, that later request can find an empty thread, which silently drops the original question.

## Decision

Replace `get_in_memory_checkpointer()` with `get_checkpointer()` in `app/memory/checkpoint.py`:

- **`DATABASE_URL` set to a real value** → return `PostgresSaver` (`langgraph-checkpoint-postgres`) backed by a small `psycopg_pool.ConnectionPool`. The connection kwargs (`autocommit=True`, `row_factory=dict_row`) are required by `PostgresSaver`. `prepare_threshold=None` disables server-side prepared statements, which transaction-mode poolers such as PgBouncer (Neon/Supabase pooled URLs) do not support. `PostgresSaver.setup()` runs on creation. It is idempotent and creates or migrates the checkpoint tables.
- **`DATABASE_URL` absent, empty, or a placeholder** (contains `your_` or equals `placeholder`, the same rule used for API keys) → return a fresh `MemorySaver`, exactly as before. Tests and the CLI stay fully offline.
- **`DATABASE_URL` absent on Vercel** (the `VERCEL` env var is set) → raise `CheckpointerUnavailableError` instead of using `MemorySaver`. A forgotten or preview-scoped env var would otherwise deploy an app that silently loses clarification state.
- **`DATABASE_URL` set but the database is unreachable** → raise `CheckpointerUnavailableError`. Falling back to `MemorySaver` silently is **not** allowed here: it would reintroduce the exact cross-request state loss this ADR fixes, with no signal to the operator (error-handling-policy: never use a fallback to hide an obvious failure). The error message never includes the connection string, because it contains credentials. The driver exception is **not** chained (`from None`), because psycopg messages can echo the host and user; only its class name is kept. The pool is closed on any failure during creation.

Serverless hardening:
- libpq `connect_timeout` and TCP keepalives, a bounded pool `timeout`, and `max_idle` below Neon's idle suspend, so a connection that died while the instance was frozen fails fast instead of hanging.
- **One pool per process per URL.** The Postgres saver is cached per `DATABASE_URL`, so repeated `create_research_graph()` calls (one per Streamlit session, or an accidental per-request build) reuse it instead of leaking pools. `MemorySaver` stays fresh per call to keep the in-process isolation that tests rely on. The pool is closed at interpreter exit.
- Postgres packages are imported lazily, so offline runs and tests do not load them.

`app/graph/builder.py` calls `get_checkpointer()`.

## Alternatives Considered

| Alternative | Reason Rejected |
|---|---|
| Keep `MemorySaver`, send full state from the client each request | Moves trusted routing state (`attempts`, `research_data`, `degraded_mode`) into client control. A client could bypass the `MAX_RESEARCH_ATTEMPTS` circuit breaker. |
| Redis checkpointer | Adds a second managed service and package. Postgres is available from the Vercel Marketplace (Neon/Supabase), and the official LangGraph saver is maintained. |
| Fall back to `MemorySaver` when Postgres is down | Silent data loss in exactly the deployment it targets. Rejected per error-handling-policy. |
| Single `psycopg.Connection` instead of a pool | Has no reconnect. A connection that went stale while the function instance was frozen would fail on the next request. The pool's `check_connection` validates connections before handing them out. |

## Consequences

### Positive
- Clarification and follow-up turns survive across serverless instances and restarts.
- Local development and the test suite are unchanged (no `DATABASE_URL` → `MemorySaver`).

### Negative / Trade-offs
- New runtime dependencies: `langgraph-checkpoint-postgres`, `psycopg[binary]`, `psycopg-pool`.
- `PostgresSaver.setup()` runs on each cold start. It is idempotent, but two cold starts racing on a first deploy can both attempt the migration, and one of them may fail with `CheckpointerUnavailableError`. That request fails, and the next cold start succeeds. Known trade-off: if it shows up in practice, run `setup()` as a deploy step and disable it at runtime.
- The runtime database role needs DDL rights because `setup()` creates the checkpoint tables.
- Checkpoint rows accumulate and hold raw conversation text (treat as PII at rest). A retention job (e.g., Vercel Cron calling `delete_thread` for old threads) is an operational follow-up.
- `test_graph_uses_separate_checkpointer_per_create_call` guarantees isolation for the in-memory path only. With Postgres, isolation is by `thread_id`, which ADR-005 already makes unique.

### Files Affected
- `app/memory/checkpoint.py` — `get_checkpointer()`, `CheckpointerUnavailableError`
- `app/graph/builder.py` — use `get_checkpointer()`
- `requirements.txt` — Postgres checkpointer dependencies

## Related

- Tests: `tests/test_checkpoint.py`
- Builds on: ADR-005 (thread ID generation)
