# ADR-009: Signal Mock Data in State (`used_mock`)

**Date:** 2026-12-14
**Status:** Accepted
**Decider:** Claude Code session — HTTP API review (reviewer finding MEDIUM: ERROR_HANDLING)

## Context

Every agent falls back to deterministic offline logic in three cases:

- No LLM is configured.
- An LLM call fails with an error `classify_llm_error` does not treat as unrecoverable. Examples are timeouts (now more likely, since calls are bounded), network errors, and malformed structured output.
- Tavily has no key or its call fails. `exec_tavily_search` then returns canned results.

Unrecoverable errors already set `degraded_mode`. The other fallbacks were silent: the web result named the configured provider ("OPENAI") over a report built partly or entirely from mock data, such as canned Microsoft figures when no Tavily key is set. `.claude/rules/error-handling-policy.md` requires a fallback to return state that lets downstream code detect it.

## Decision

Add `used_mock: bool` to `ResearchAssistantState`. It is True when any agent in the current turn used offline fallback logic instead of a live LLM or search result.

- Agents only ever write `used_mock: True`, on each fallback path. They never write False, so a later live node cannot hide an earlier fallback. There is no reducer: a reducer would also combine the turn-start reset with the previous turn's True.
- `build_initial_inputs` resets it to False for each new query, together with the other per-query fields.
- Mock search results carry `is_mock: True` (`tavily_search.MOCK_RESULT_FLAG`). `research_agent` sets `used_mock` when any result it adds is mock. A per-result flag, rather than a changed return type, keeps `exec_tavily_search`'s contract and its test doubles unchanged.
- The API's result event carries `used_mock`. The web UI shows a warning on the report when it is True.

The query-condensation heuristic in `resolve_query_context` also counts as a fallback. This was amended after review: the search and the report are built on the query it produces, so a heuristic rewrite after a failed LLM call changes the findings. `resolve_query_context_with_fallback` reports it, and the research and synthesis agents set `used_mock` from it. A single-message conversation needs no rewrite and is never flagged.

`used_mock` is also reset on clarification turns, so the checkpoint never keeps a stale True from the clarifying question. The answer is produced by this turn's nodes, which run again from clarity.

## Alternatives Considered

| Alternative | Reason Rejected |
|---|---|
| Treat every LLM failure as `degraded_mode` | Turns transient errors into "Research unavailable" even when a useful fallback report exists |
| Report only `provider = None` when anything is mocked | Hides which provider was configured, and cannot express a partly live run |
| `Annotated[bool, operator.or_]` reducer | The new-query reset (False) would be OR-ed with the stale True and never clear |

## Consequences

### Positive
- The user can tell a live report from one that contains fallback or canned data.
- The fallback paths now satisfy the error-handling policy.

### Negative / Trade-offs
- One more state field, written by four agents.
- The flag is per turn, not per section of the report. It says that something was mocked, not which part.

### Files Affected
- `app/schemas/state.py`, `app/utils/ui_helpers.py`
- `app/agents/*.py`, `app/tools/tavily_search.py`
- `app/server/events.py`, `web/src` (display)

## Related

- Complements: `degraded_mode` circuit breaker (unrecoverable errors)
- Tests: `test_agent_fallbacks_set_used_mock` and `test_mock_search_results_set_used_mock` in `tests/test_graph.py`
