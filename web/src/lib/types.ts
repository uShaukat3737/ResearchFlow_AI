/** Shapes of the research API (app/server). Keep in sync with app/server/events.py. */

export const STAGES = [
  { id: "clarity_agent", title: "Clarity Agent", chip: "CLARITY", description: "Validates scope & intent" },
  { id: "research_agent", title: "Research Agent", chip: "RESEARCH", description: "Web search + confidence scoring" },
  { id: "validator_agent", title: "Validator Agent", chip: "VALIDATION", description: "Quality audit & gap detection" },
  { id: "synthesis_agent", title: "Synthesis Agent", chip: "SYNTHESIS", description: "Executive brief & citations" },
] as const;

export type StageId = (typeof STAGES)[number]["id"];
export type StageStatus = "pending" | "active" | "complete" | "skipped";

export interface StageDetails {
  clarity_status?: "clear" | "needs_clarification";
  confidence_score?: number;
  attempts?: number;
  validation_result?: "sufficient" | "insufficient" | null;
  validator_feedback?: string | null;
  degraded_mode?: string | null;
  source_count?: number;
}

export interface Source {
  title: string;
  url: string;
  snippet: string;
}

export type ResultKind = "report" | "clarification" | "degraded";

export interface ResearchResult {
  kind: ResultKind;
  message: string;
  sources: Source[];
  confidence_score: number | null;
  attempts: number | null;
  validation_result: "sufficient" | "insufficient" | null;
  /** Provider that served the run; null means offline mock data. */
  provider: string | null;
  /** Some agent used offline fallback logic or canned search results this turn (ADR-009). */
  used_mock: boolean;
  elapsed_ms: number;
}

export type ResearchEvent =
  | { type: "stage_started"; node: StageId }
  | { type: "stage"; node: StageId; details: StageDetails }
  | { type: "result"; result: ResearchResult }
  | { type: "error"; message: string };

export interface ProviderOption {
  id: string;
  label: string;
}

export interface ProvidersResponse {
  providers: ProviderOption[];
  default: string | null;
}
