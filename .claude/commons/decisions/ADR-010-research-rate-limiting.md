# ADR-010: Rate Limit Research Runs (Per Client and Global)

**Date:** 2026-12-20
**Status:** Accepted
**Decider:** Claude Code session — KNOWN_ISSUES HIGH: `/api/research` has no authentication or rate limit

## Context

Every `POST /api/research` runs the pipeline, which spends LLM and Tavily quota. Anyone with the deployment URL could start runs without limit. The existing guards do not bound spend: the 409 busy guard is per conversation, and the 429 capacity cap (`MAX_CONCURRENT_RUNS`) only bounds concurrency within one instance. Vercel runs many instances, so any limit kept in process memory is per instance and can be bypassed.

## Decision

`app/server/rate_limit.py` applies two fixed-window rules to each research run:

| Rule | Window | Default | Variable |
|---|---|---|---|
| Per client address | 1 hour | 20 | `RESEARCH_LIMIT_PER_CLIENT_PER_HOUR` |
| Global, all clients | 1 day | 500 | `RESEARCH_LIMIT_PER_DAY` |

Setting a limit to `0` disables that rule. Invalid values fall back to the default and are reported by `settings.find_configuration_problems()`, as is disabling both rules on Vercel.

- **Storage.** With `DATABASE_URL`, counters live in the `research_rate_limits` table. Each increment is one atomic `INSERT … ON CONFLICT DO UPDATE … RETURNING hits`, so concurrent instances never lose one. The store uses the checkpointer's pool (`checkpoint.get_postgres_pool()`), so it adds no connections per instance. A check holds one pooled connection for all its statements and waits at most `POOL_WAIT_SECONDS` (3s) for it, not the checkpointer's 8s. Without `DATABASE_URL` (local only; Vercel refuses research before the limiter is consulted, ADR-007) counters live in process memory.
- **Client identity.** On Vercel the address comes from the first header among `x-vercel-forwarded-for`, `x-real-ip` and `x-forwarded-for` (first entry) that holds a valid IP address, all set by Vercel's edge. Elsewhere it is the socket peer, and forwarded headers are ignored, since no trusted proxy overwrites them. An IPv6 address counts as its /64, since one client typically controls a whole /64, and an IPv4-mapped IPv6 address counts as its IPv4 address. The address is stored as an unsalted `sha256`. That is pseudonymization, not anonymization: an IPv4 hash can be reversed by enumeration.
- **Global rule as the hard bound.** Vercel's documentation does not promise that a client can never influence the forwarded headers, and addresses can be rotated. The daily global cap bounds total spend regardless. Once it is spent, requests are denied after a read-only `SELECT`, with nothing written, so rotating addresses cannot grow the table. It is only counted once the client rule allows the run, so one client over its own limit cannot exhaust everyone's daily budget.
- **What counts.** The check runs last in `research()`, after validation, the busy and capacity guards and the graph build. A request refused for any other reason (400, 409, capacity 429, 503) spends no allowance.
- **Time budget.** `RUN_DEADLINE_SECONDS` counts from the request's arrival, not the pipeline's start, so the graph build and this check spend the same budget, and the worst case stays under `maxDuration`.
- **Failure mode: closed.** If the counters cannot be read or written (`RateLimitUnavailableError`, raised without driver messages, which can echo the DSN), the request gets 503 and releases its slot. Failing open would make a database outage an unmetered window.
- **Response.** 429 with a `Retry-After` header (seconds to the window's end) and a user-facing `detail` that the web UI already displays.
- **Retention.** Each instance deletes windows older than the longest rule at most hourly, so a client hash is kept for at most about a day plus an hour. Cleanup is best effort: a failed `DELETE` is logged and retried on the next check, and never fails the request.

## Alternatives Considered

| Alternative | Reason Rejected |
|---|---|
| In-memory limiter only | Per instance on Vercel: bypassed by load spreading, reset on every cold start |
| Vercel WAF rate limiting only | Configured outside the repo, untestable here, and depends on the plan; still recommended as an extra layer |
| Redis / Upstash | New dependency and service, while Postgres is already required on Vercel |
| Sliding window or token bucket | More state and SQL for little gain at these volumes; fixed windows allow at most 2x a limit at a window boundary |
| Authentication (access token) | Changes the product (login or a shared secret in the client). Rate limiting bounds spend without it; auth remains an option |
| Fail open on limiter errors | A database outage would remove the limit entirely |

## Consequences

### Positive
- Total LLM and search spend per day is bounded on any deployment, by default.
- One client cannot monopolize the service or lock others out of the daily budget.
- Limits hold across serverless instances and cold starts.

### Negative / Trade-offs
- Clients behind one NAT share an allowance.
- Fixed windows allow a burst of up to twice a limit across a window boundary.
- An attacker can still use the whole daily budget, denying service to others until the window resets. The cap limits cost, not availability.
- Two to four short statements on one pooled connection per research request. They share the checkpointer's small pool (`POOL_MAX_SIZE = 2`), so under load a check can wait up to 3s, then refuses with 503.
- A denied request briefly holds a capacity slot during the check, and a check that passes uses up a unit of allowance even if the run then fails to start or the client disconnects. This is accepted so that 409 and capacity refusals never spend allowance.
- Outside Vercel behind a reverse proxy that the app does not trust (Docker, nginx), every client appears as the proxy's address and shares one allowance.
- `CREATE TABLE IF NOT EXISTS` runs lazily at first use per instance. A concurrent-creation race is caught (`UniqueViolation`/`DuplicateTable`).

### Files Affected
- `app/server/rate_limit.py` — rules, stores, limiter, factory
- `app/server/api.py` — `client_address()`, check in `research()`, 429 and 503 responses
- `app/memory/checkpoint.py` — `get_postgres_pool()`
- `app/settings.py`, `.env.example` — the two limit variables and their checks

## Related

- Reviewer findings (rate limiting review): HIGH pre-run time outside the deadline; MEDIUM pool contention, cleanup failure failing requests, writes after the global cap, IPv6 rotation. All fixed as described above.
- Tests: `tests/test_rate_limit.py` (the real-SQL tests run when `TEST_DATABASE_URL` is set), rate limit tests in `tests/test_api.py`, `test_get_postgres_pool_*` in `tests/test_checkpoint.py`
- Builds on: ADR-007 (durable Postgres checkpointer)
