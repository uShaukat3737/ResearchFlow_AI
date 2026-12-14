# Known Issues

Open issues in ResearchFlow AI as of 2026-12-14. These come from the deployment work and three review rounds of the web API, the checkpointer and the agents. The fixed findings are recorded in the ADRs (`.claude/commons/decisions/`) and in the reviewer's notes (`.claude/agent-memory/langgraph-assistant-reviewer/`).

Severity follows the project's reviewer scale: HIGH, MEDIUM, LOW, INFO.

## Needs a decision

### HIGH: `/api/research` has no authentication or rate limit
Anyone with the deployment URL can run research and spend your LLM and Tavily quota. Thread ids are unguessable uuid4s, so one user cannot read another's conversation, but nothing limits who can start runs.
- **Options:** Vercel WAF rate limiting or Deployment Protection, with no code change. Or an access token checked by the API.
- **Where:** `app/server/api.py`

## Planned work

### Environment configuration (restructure planned)
The project has no `.env` file and no committed template. Configuration is spread across environment variables documented only in the README and CLAUDE.md. Without keys, the app silently runs as an offline demo on mock data.
- **Variables in use:**
  - `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`
  - `TAVILY_API_KEY`
  - `LLM_PROVIDER`, `OLLAMA_MODEL`, `GROQ_MODEL`
  - `DATABASE_URL`
  - `VERCEL`, set by Vercel itself
- **Loaded by:** `load_dotenv()` in `api/index.py`, `main.py`, `streamlit_app.py` and `test_condensation.py`. Each reads `os.getenv` directly, so there is no central settings module.
- **Planned:** restructure so the project ships an env setup, for example:
  - a committed `.env.example`
  - one settings module that validates the variables
  - matching Vercel Environment Variables
  - `.env` itself stays gitignored.

## Deployment

### MEDIUM: concurrency guards are per instance
The busy guard (409, one run per conversation) and the capacity cap (429) live in process memory. On Vercel, two instances can run the same conversation at once and fork its checkpoints.
- **Fix:** a lock in Postgres, such as an advisory lock keyed on the thread id.
- **Where:** `app/server/api.py`, ADR-007

### MEDIUM: checkpoint `setup()` race on concurrent cold starts
Two first-ever cold starts can run the checkpoint migrations at the same moment. The trade-off is documented in ADR-007.
- **Fix:** run `setup()` once at deploy time.
- **Where:** `app/memory/checkpoint.py`

### LOW: no checkpoint retention
Conversations, including user queries, stay in Postgres indefinitely. The same applies to in-memory `MemorySaver` growth in a long-running local server.
- **Fix:** a scheduled cleanup of old threads, plus a stated retention period.
- **Where:** ADR-007

### INFO: Postgres pipeline mode behind a pooler
`PostgresSaver` uses libpq pipeline mode. This needs checking against the production pooler (PgBouncer 1.21 or newer, Neon or Supabase). If it fails, use a direct (non-pooled) URL for `setup()`.

## Timeouts and budget

### LOW: the 45s report timeout may be tight
A slow but healthy provider writing a long report can hit the 45s limit. With no retries, the run then falls back to a mock report, flagged as such.
- **Fix:** tune `SYNTHESIS_REQUEST_TIMEOUT_SECONDS` from observed latencies, or stream the report.
- **Where:** `app/utils/llm_router.py`

### LOW: timeouts apply per network read, not per call
The httpx timeout bounds each read. A response that trickles in slowly is not bounded by the total-time budget.
- **Where:** `app/utils/llm_router.py`, `RUN_DEADLINE_SECONDS` in `app/server/api.py`

### LOW: Ollama clients have no request timeout
Ollama is local only and never offered on Vercel. The run deadline still stops new steps, but a hung local call can block its step indefinitely.
- **Where:** `app/utils/llm_router.py`

## Error handling

### LOW: `classify_llm_error` matches substrings
Words like "limit" and "auth", or "429"/"401"/"403" anywhere in an error message or request id, can wrongly trip `degraded_mode`.
- **Fix:** match on exception type and status code first, then use word-boundary patterns.
- **Where:** `app/utils/llm_router.py`

### LOW: agents log raw exception text
`logger.warning(f"... {e}")` can write provider error bodies to the server log.
- **Where:** `app/agents/*.py`

### LOW: `_RunStreamResponse` bypasses `StreamingResponse.__call__`
A `background=` task would never run. None is passed today. A non-`OSError` raised by `send` surfaces as an `ExceptionGroup`.
- **Where:** `app/server/api.py`

## Test gaps

- **INFO:** no direct test of `classify_llm_error` with a real `google.genai.errors.ClientError` for codes 401, 403, 429 and 400 (400 must return `None`).
- **INFO:** the provider-timeout test reads private SDK field names (`request_timeout`, `default_request_timeout`), so an SDK upgrade can break it even when behavior is correct.
- **INFO:** frontend components have no rendering tests. Only the logic in `web/src/lib` is unit tested. The UI was checked by driving it in a headless browser.

## Not yet verified

- A real Vercel deployment: the build, the `/api` rewrite, function bundle size on Linux, and whether your plan allows `maxDuration: 300`.
- Real provider and Tavily calls. Every end-to-end check so far ran on mock data.
- Disconnect handling and the 275s worst-case budget on Vercel's runtime.
