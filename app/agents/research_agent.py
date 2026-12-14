import os
import logging
from typing import List
from pydantic import BaseModel, Field
from langchain_core.messages import HumanMessage
from app.schemas.state import ResearchAssistantState
from app.tools.tavily_search import MOCK_RESULT_FLAG, exec_tavily_search
from app.prompts.research_prompt import RESEARCH_QUERY_PROMPT, RESEARCH_EVALUATION_PROMPT
from app.prompts.sanitize import escape_prompt_delimiters
from app.utils.llm_router import get_llm, classify_llm_error

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3

class ResearchEvaluation(BaseModel):
    confidence_score: int = Field(description="A confidence score from 0-10 on the richness and completeness of the retrieved research.")
    reasoning: str = Field(description="Rationale behind assigning this score.")

def run_research_agent(state: ResearchAssistantState) -> dict:
    """
    Research Agent node. Runs target searches and self-evaluates confidence.
    FALLBACK: without a working LLM, searches the raw query and scores confidence by
    keyword; with mock search results or any such fallback, sets used_mock (ADR-009).
    """
    # 1. Circuit breaker: if we are already in degraded mode, bypass immediately
    if state.get("degraded_mode"):
        return {}

    messages = state.get("messages", [])
    attempts = state.get("attempts", 0)
    current_data = state.get("research_data") or []

    if not messages:
        return {"research_data": current_data, "attempts": attempts, "confidence_score": 0}

    if attempts >= MAX_ATTEMPTS:
        return {"research_data": current_data, "attempts": attempts, "confidence_score": 0}

    from app.utils.llm_router import resolve_query_context_with_fallback
    latest_query, query_from_heuristic = resolve_query_context_with_fallback(messages)
    feedback = state.get("validator_feedback") or "No prior feedback. Initial search round."


    llm = get_llm(temperature=0.0, is_synthesis=False)
    # Agents only ever write used_mock=True, so a live node cannot hide an earlier fallback (ADR-009)
    used_mock = llm is None or query_from_heuristic

    # Step 1: Formulate search query.
    search_query = str(latest_query)
    if llm is not None:
        try:
            # Untrusted query and LLM feedback must not close their delimiters (ADR-008)
            prompt_content = RESEARCH_QUERY_PROMPT.format(
                query=escape_prompt_delimiters(latest_query), feedback=escape_prompt_delimiters(feedback)
            )
            response = llm.invoke([HumanMessage(content=prompt_content)])
            search_query = response.content.strip().strip('"').strip("'")
        except Exception as e:
            classification = classify_llm_error(e)
            if classification:
                logger.error(f"Research Agent query formulation: unrecoverable API error: {classification}")
                return {
                    "degraded_mode": classification,
                    "confidence_score": 0,
                    "attempts": attempts + 1
                }
            logger.warning(f"Research Agent query formulation failed, using direct query: {e}")
            used_mock = True
    else:
        # In mock mode, append feedback so the captured query differs from bare user query
        actual_feedback = state.get("validator_feedback")
        if actual_feedback:
            search_query = f"{latest_query} {actual_feedback}"

    logger.info(f"Research Agent search query: '{search_query}' (Attempt {attempts + 1})")

    # Step 2: Execute search and deduplicate by URL (ADR-003)
    new_results = exec_tavily_search(search_query)
    if any(r.get(MOCK_RESULT_FLAG) for r in new_results):
        used_mock = True
    seen_urls = {r["url"] for r in current_data}
    deduped_new = [r for r in new_results if r.get("url") not in seen_urls]
    updated_data = current_data + deduped_new
    new_attempts = attempts + 1

    # Step 3: Self-evaluate confidence score (0-10) using LLM
    mock_flag = {"used_mock": True} if used_mock else {}
    if not deduped_new:
        return {"research_data": updated_data, "attempts": new_attempts, "confidence_score": 0, **mock_flag}

    confidence_score = 5
    if llm is not None:
        try:
            structured_eval = llm.with_structured_output(ResearchEvaluation)
            results_str = "\n\n".join([
                f"Title: {r['title']}\nContent: {r['content']}"
                for r in deduped_new
            ])
            eval_prompt = RESEARCH_EVALUATION_PROMPT.format(
                query=escape_prompt_delimiters(latest_query), results=escape_prompt_delimiters(results_str)
            )
            eval_result = structured_eval.invoke([HumanMessage(content=eval_prompt)])
            confidence_score = eval_result.confidence_score
        except Exception as e:
            classification = classify_llm_error(e)
            if classification:
                logger.error(f"Research Agent self-evaluation: unrecoverable API error: {classification}")
                return {
                    "degraded_mode": classification,
                    "research_data": updated_data,
                    "attempts": new_attempts,
                    "confidence_score": 0
                }
            logger.warning(f"Research Agent self-evaluation failed, using fallback: {e}")
            mock_flag = {"used_mock": True}
            if any(kw in search_query.lower() for kw in ["microsoft", "apple", "nvidia"]):
                confidence_score = 8
    else:
        # Mock fallback confidence scoring
        if any(kw in search_query.lower() for kw in ["microsoft", "apple", "nvidia"]):
            confidence_score = 8
        else:
            confidence_score = 5

    return {
        "research_data": updated_data,
        "attempts": new_attempts,
        "confidence_score": confidence_score,
        **mock_flag,
    }
