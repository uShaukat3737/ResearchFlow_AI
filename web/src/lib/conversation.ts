import type { SseMessage } from "./sse";
import { STAGES, type ResearchEvent, type ResearchResult, type StageDetails, type StageId, type StageStatus } from "./types";

export interface CompletedStage {
  node: StageId;
  details: StageDetails;
}

export interface Turn {
  id: string;
  query: string;
  submittedAt: number;
  /** Submitted while the previous turn was waiting for a clarification answer. */
  isClarificationAnswer: boolean;
  status: "running" | "done" | "failed";
  activeStage: StageId | null;
  completed: CompletedStage[];
  result: ResearchResult | null;
  error: string | null;
}

export interface ConversationState {
  threadId: string | null;
  turns: Turn[];
}

export type ConversationAction =
  | { type: "session_started"; threadId: string }
  | { type: "turn_submitted"; turnId: string; query: string; submittedAt: number }
  | { type: "event"; turnId: string; event: ResearchEvent }
  | { type: "turn_failed"; turnId: string; message: string };

export const initialConversation: ConversationState = { threadId: null, turns: [] };

const STAGE_IDS = new Set<string>(STAGES.map((stage) => stage.id));

function isStageId(value: unknown): value is StageId {
  return typeof value === "string" && STAGE_IDS.has(value);
}

export function awaitingClarification(state: ConversationState): boolean {
  const last = state.turns[state.turns.length - 1];
  return last?.status === "done" && last.result?.kind === "clarification";
}

export function isRunning(state: ConversationState): boolean {
  return state.turns.some((turn) => turn.status === "running");
}

function applyEvent(turn: Turn, event: ResearchEvent): Turn {
  switch (event.type) {
    case "stage_started":
      return { ...turn, activeStage: event.node };
    case "stage":
      return {
        ...turn,
        activeStage: turn.activeStage === event.node ? null : turn.activeStage,
        completed: [...turn.completed, { node: event.node, details: event.details }],
      };
    case "result":
      return { ...turn, status: "done", activeStage: null, result: event.result };
    case "error":
      return { ...turn, status: "failed", activeStage: null, error: event.message };
  }
}

function updateTurn(state: ConversationState, turnId: string, update: (turn: Turn) => Turn): ConversationState {
  if (!state.turns.some((turn) => turn.id === turnId)) return state; // late event from a previous session
  return { ...state, turns: state.turns.map((turn) => (turn.id === turnId ? update(turn) : turn)) };
}

export function conversationReducer(state: ConversationState, action: ConversationAction): ConversationState {
  switch (action.type) {
    case "session_started":
      return { threadId: action.threadId, turns: [] };
    case "turn_submitted":
      return {
        ...state,
        turns: [
          ...state.turns,
          {
            id: action.turnId,
            query: action.query,
            submittedAt: action.submittedAt,
            isClarificationAnswer: awaitingClarification(state),
            status: "running",
            activeStage: null,
            completed: [],
            result: null,
            error: null,
          },
        ],
      };
    case "event":
      return updateTurn(state, action.turnId, (turn) => applyEvent(turn, action.event));
    case "turn_failed":
      return updateTurn(state, action.turnId, (turn) => ({ ...turn, status: "failed", activeStage: null, error: action.message }));
  }
}

export function latestDetails(turn: Turn, node: StageId): StageDetails | null {
  for (let i = turn.completed.length - 1; i >= 0; i--) {
    if (turn.completed[i].node === node) return turn.completed[i].details;
  }
  return null;
}

export function stageStatuses(turn: Turn): Record<StageId, StageStatus> {
  const done = new Set(turn.completed.map((stage) => stage.node));
  const synthesisReached = done.has("synthesis_agent") || turn.activeStage === "synthesis_agent";
  const statuses = {} as Record<StageId, StageStatus>;
  for (const { id } of STAGES) {
    if (turn.activeStage === id) statuses[id] = "active";
    else if (done.has(id)) statuses[id] = "complete";
    else if (id === "validator_agent" && synthesisReached && done.has("research_agent")) statuses[id] = "skipped";
    else statuses[id] = "pending";
  }
  return statuses;
}

/** Converts a raw SSE message to a typed event; anything unexpected is dropped. */
export function parseResearchEvent(message: SseMessage): ResearchEvent | null {
  let data: Record<string, unknown>;
  try {
    data = JSON.parse(message.data) as Record<string, unknown>;
  } catch {
    return null;
  }
  switch (message.event) {
    case "stage_started":
      return isStageId(data.node) ? { type: "stage_started", node: data.node } : null;
    case "stage":
      return isStageId(data.node) ? { type: "stage", node: data.node, details: (data.details ?? {}) as StageDetails } : null;
    case "result":
      return typeof data.kind === "string" ? { type: "result", result: data as unknown as ResearchResult } : null;
    case "error":
      return { type: "error", message: typeof data.message === "string" ? data.message : "Research failed." };
    default:
      return null;
  }
}
