"""Server-sent events emitted by the research endpoint, built from LangGraph state."""
import json
from typing import Any, Dict, List, Optional

from app.utils.ui_helpers import extract_final_report

EVENT_STAGE_STARTED = "stage_started"
EVENT_STAGE = "stage"
EVENT_RESULT = "result"
EVENT_ERROR = "error"

RESULT_REPORT = "report"
RESULT_CLARIFICATION = "clarification"
RESULT_DEGRADED = "degraded"

# State fields a node update may carry that the UI shows on its stage card.
STAGE_DETAIL_FIELDS = (
    "clarity_status",
    "confidence_score",
    "attempts",
    "validation_result",
    "validator_feedback",
    "degraded_mode",
)
SOURCE_SNIPPET_MAX_CHARS = 280
# Source URLs come from web search results: only plain web links may reach the UI as hrefs.
SAFE_URL_SCHEMES = ("http://", "https://")
UNTITLED_SOURCE = "Untitled source"


def format_sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def summarize_stage(node: str, update: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Reduce a node's state update to the fields the UI displays."""
    update = update or {}
    details = {field: update[field] for field in STAGE_DETAIL_FIELDS if field in update}
    if "research_data" in update:
        details["source_count"] = len(update["research_data"] or [])
    return {"node": node, "details": details}


def summarize_sources(research_data: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    sources = []
    for item in research_data or []:
        url = str(item.get("url", ""))
        if not url.lower().startswith(SAFE_URL_SCHEMES):
            url = ""
        content = str(item.get("content", ""))
        snippet = content[:SOURCE_SNIPPET_MAX_CHARS] + ("…" if len(content) > SOURCE_SNIPPET_MAX_CHARS else "")
        sources.append({"title": str(item.get("title") or url or UNTITLED_SOURCE), "url": url, "snippet": snippet})
    return sources


def build_result(state_values: Dict[str, Any], provider: Optional[str], elapsed_ms: int) -> Dict[str, Any]:
    """Final event of a run: the report, a clarification question, or a degraded-mode notice."""
    message = extract_final_report(state_values.get("messages", [])) or ""
    if state_values.get("degraded_mode"):
        kind = RESULT_DEGRADED
    elif state_values.get("clarity_status") == "needs_clarification":
        kind = RESULT_CLARIFICATION
    else:
        kind = RESULT_REPORT
    is_report = kind == RESULT_REPORT
    return {
        "kind": kind,
        "message": message,
        "sources": summarize_sources(state_values.get("research_data", [])) if is_report else [],
        "confidence_score": state_values.get("confidence_score") if is_report else None,
        "attempts": state_values.get("attempts") if is_report else None,
        "validation_result": state_values.get("validation_result") if is_report else None,
        "provider": provider,
        # Any agent fell back to offline logic or canned search results this turn (ADR-009)
        "used_mock": bool(state_values.get("used_mock")),
        "elapsed_ms": elapsed_ms,
    }
