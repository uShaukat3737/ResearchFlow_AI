import os
import logging
import re
from langchain_core.messages import SystemMessage, AIMessage, HumanMessage
from app.schemas.state import ResearchAssistantState
from app.prompts.synthesis_prompt import SYNTHESIS_SYSTEM_PROMPT, SYNTHESIS_HUMAN_PROMPT
from app.prompts.sanitize import escape_prompt_delimiters
from app.utils.llm_router import get_llm, classify_llm_error

logger = logging.getLogger(__name__)

def run_synthesis_agent(state: ResearchAssistantState) -> dict:
    """
    Synthesis Agent node. Creates a business research report from retrieved data.
    FALLBACK: when no API key is present, builds a data-driven report from research_data
    without injecting any hardcoded facts or boilerplate. The same fallback runs when the
    LLM call fails transiently; both set used_mock (ADR-009).
    """
    # 1. Circuit breaker: if we are in degraded mode, output the specific error message
    degraded = state.get("degraded_mode")
    if degraded:
        logger.warning(f"Synthesis Agent: running in degraded mode due to {degraded}")
        return {"messages": [AIMessage(content=f"Research unavailable due to {degraded}")]}

    messages = state.get("messages", [])
    from app.utils.llm_router import resolve_query_context_with_fallback
    latest_query, query_from_heuristic = resolve_query_context_with_fallback(messages)
    research_data = state.get("research_data") or []


    research_str = ""
    for idx, r in enumerate(research_data, 1):
        research_str += f"[{idx}] Source: {r.get('title', 'Untitled')}\n"
        research_str += f"    URL: {r.get('url', '')}\n"
        research_str += f"    Content: {r.get('content', '')}\n\n"

    llm = get_llm(temperature=0.3, is_synthesis=True)

    if llm is not None:
        try:
            # Untrusted text must not close its delimiter (ADR-008). Braces need no escaping:
            # str.format substitutes arguments as-is and never re-parses them.
            safe_query = escape_prompt_delimiters(latest_query)
            system_msg = SystemMessage(content=SYNTHESIS_SYSTEM_PROMPT.format(query=safe_query))
            # Research data goes in HumanMessage — user-level authority, not system-level (ADR-006)
            # Web content must not close the <research_data> delimiter (ADR-008)
            safe_research = escape_prompt_delimiters(research_str)
            human_msg = HumanMessage(content=SYNTHESIS_HUMAN_PROMPT.format(research_data=safe_research))
            response = llm.invoke([system_msg, human_msg])
            # A report written for a heuristic query is a fallback too (ADR-009)
            mock_flag = {"used_mock": True} if query_from_heuristic else {}
            return {"messages": [AIMessage(content=response.content)], **mock_flag}
        except Exception as e:
            classification = classify_llm_error(e)
            if classification:
                logger.error(f"Synthesis Agent: unrecoverable API error: {classification}")
                return {"messages": [AIMessage(content=f"Research unavailable due to {classification}")]}
            logger.warning(f"Synthesis Agent LLM call failed, using mock fallback: {e}")

    # Data-driven mock fallback — ADR-004
    subject = str(latest_query).strip()
    subject_title = " ".join(w.capitalize() for w in subject.split())

    findings = ""
    for idx, r in enumerate(research_data, 1):
        findings += f"- **{r.get('title', 'Untitled')}**\n"
        findings += f"  *Summary*: {r.get('content', '')}\n"
        findings += f"  *Source*: [{r.get('title', 'Link')}]({r.get('url', '')})\n\n"

    quant_lines = _extract_quantitative_lines(research_data)
    if quant_lines:
        table_section = "### Quantitative Data from Sources\n\n"
        table_section += "| # | Data Point | Source |\n|---|---|---|\n"
        for item in quant_lines:
            table_section += f"| {item['idx']} | {item['text']} | {item['source']} |\n"
    else:
        table_section = "### Financial & Quantitative Data\n\nNo quantitative data retrieved from search results."

    if not research_data:
        findings = "_No research data was retrieved. Try a more specific query._\n"

    report_content = f"""# Business Research Report: {subject_title}
 
## 1. Executive Summary
This report presents findings on **{subject_title}** based on web research retrieved by the ResearchFlow AI pipeline.

## 2. Key Findings

{findings}

## 3. Data Points

{table_section}

## 4. Sources
{_format_sources(research_data)}

---
*Report synthesized by **ResearchFlow AI Multi-Agent Network**.*"""

    return {"messages": [AIMessage(content=report_content.strip())], "used_mock": True}


def _extract_quantitative_lines(research_data: list) -> list:
    """Return rows of quantitative facts (lines containing $, %, billion, million)."""
    pattern = re.compile(r'(\$[\d.,]+[BMK]?|\d+[\.,]?\d*\s*%|[\d.,]+\s*(?:billion|million|trillion))', re.IGNORECASE)
    rows = []
    for r in research_data:
        content = r.get("content", "")
        source = r.get("title", "Unknown")
        for sentence in re.split(r'[.!?]', content):
            if pattern.search(sentence):
                text = sentence.strip()
                if text:
                    safe_text = text[:120].replace("|", "\\|")
                    safe_source = source.replace("|", "\\|")
                    rows.append({"idx": len(rows) + 1, "text": safe_text, "source": safe_source})
                if len(rows) >= 10:
                    return rows
    return rows


def _format_sources(research_data: list) -> str:
    if not research_data:
        return "_No sources retrieved._"
    lines = []
    for idx, r in enumerate(research_data, 1):
        lines.append(f"{idx}. [{r.get('title', 'Untitled')}]({r.get('url', '')})")
    return "\n".join(lines)
