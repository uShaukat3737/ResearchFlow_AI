import { describe, expect, it } from "vitest";
import {
  awaitingClarification,
  conversationReducer,
  initialConversation,
  isRunning,
  parseResearchEvent,
  stageStatuses,
  type ConversationAction,
  type ConversationState,
} from "./conversation";
import type { ResearchResult } from "./types";

const report: ResearchResult = {
  kind: "report",
  message: "## Microsoft\nRevenue grew.",
  sources: [{ title: "Earnings", url: "https://example.com", snippet: "..." }],
  confidence_score: 8,
  attempts: 1,
  validation_result: null,
  provider: null,
  used_mock: true,
  elapsed_ms: 1200,
};

function run(actions: ConversationAction[]): ConversationState {
  return actions.reduce(conversationReducer, initialConversation);
}

const submit = (id: string, query = "Microsoft earnings"): ConversationAction => ({
  type: "turn_submitted",
  turnId: id,
  query,
  submittedAt: 0,
});

describe("conversationReducer", () => {
  it("tracks the active stage, completed stages and a skipped validator", () => {
    const midway = run([
      { type: "session_started", threadId: "t-1" },
      submit("a"),
      { type: "event", turnId: "a", event: { type: "stage_started", node: "clarity_agent" } },
      { type: "event", turnId: "a", event: { type: "stage", node: "clarity_agent", details: { clarity_status: "clear" } } },
      { type: "event", turnId: "a", event: { type: "stage_started", node: "research_agent" } },
    ]);
    expect(isRunning(midway)).toBe(true);
    expect(stageStatuses(midway.turns[0])).toEqual({
      clarity_agent: "complete",
      research_agent: "active",
      validator_agent: "pending",
      synthesis_agent: "pending",
    });

    const remaining: ConversationAction[] = [
      { type: "event", turnId: "a", event: { type: "stage", node: "research_agent", details: { confidence_score: 8 } } },
      { type: "event", turnId: "a", event: { type: "stage_started", node: "synthesis_agent" } },
      { type: "event", turnId: "a", event: { type: "stage", node: "synthesis_agent", details: {} } },
      { type: "event", turnId: "a", event: { type: "result", result: report } },
    ];
    const done = remaining.reduce(conversationReducer, midway);
    expect(isRunning(done)).toBe(false);
    expect(done.turns[0].result).toEqual(report);
    expect(stageStatuses(done.turns[0]).validator_agent).toBe("skipped");
  });

  it("awaits clarification after a clarification result until the next turn is submitted", () => {
    const clarification: ResearchResult = { ...report, kind: "clarification", message: "Which company?", sources: [] };
    const asked = run([submit("a", "their numbers?"), { type: "event", turnId: "a", event: { type: "result", result: clarification } }]);
    expect(awaitingClarification(asked)).toBe(true);
    expect(stageStatuses(asked.turns[0]).research_agent).toBe("pending");

    const answering = conversationReducer(asked, submit("b", "Microsoft"));
    expect(answering.turns[1].isClarificationAnswer).toBe(true);
    expect(awaitingClarification(answering)).toBe(false);
  });

  it("marks a turn failed on an error event or a transport failure", () => {
    const viaEvent = run([submit("a"), { type: "event", turnId: "a", event: { type: "error", message: "Pipeline failed." } }]);
    expect(viaEvent.turns[0]).toMatchObject({ status: "failed", error: "Pipeline failed." });

    const viaTransport = run([submit("a"), { type: "turn_failed", turnId: "a", message: "Network error" }]);
    expect(viaTransport.turns[0]).toMatchObject({ status: "failed", error: "Network error" });
    expect(isRunning(viaTransport)).toBe(false);
  });

  it("ignores late events for turns of a previous session", () => {
    const fresh = run([submit("a"), { type: "session_started", threadId: "t-2" }]);
    expect(fresh.turns).toEqual([]);
    expect(conversationReducer(fresh, { type: "event", turnId: "a", event: { type: "result", result: report } })).toBe(fresh);
  });
});

describe("parseResearchEvent", () => {
  it("maps known SSE messages to typed events", () => {
    expect(parseResearchEvent({ event: "stage_started", data: '{"node":"research_agent"}' })).toEqual({
      type: "stage_started",
      node: "research_agent",
    });
    expect(parseResearchEvent({ event: "result", data: JSON.stringify(report) })).toEqual({ type: "result", result: report });
  });

  it("rejects unknown events, unknown stages and malformed JSON", () => {
    expect(parseResearchEvent({ event: "mystery", data: "{}" })).toBeNull();
    expect(parseResearchEvent({ event: "stage", data: '{"node":"rm_agent","details":{}}' })).toBeNull();
    expect(parseResearchEvent({ event: "stage", data: "{not json" })).toBeNull();
  });
});
