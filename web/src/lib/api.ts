import { parseResearchEvent } from "./conversation";
import { createSseParser } from "./sse";
import type { ProvidersResponse, ResearchEvent } from "./types";

/** Error with a message safe to show to the user. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const STATUS_MESSAGES: Record<number, string> = {
  409: "A research run is already in progress for this session.",
  429: "The research service is busy. Please try again in a moment.",
  503: "Conversation storage is temporarily unavailable. Please try again shortly.",
};

async function toApiError(response: Response): Promise<ApiError> {
  let detail: unknown;
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail;
  } catch {
    detail = undefined;
  }
  const message =
    typeof detail === "string"
      ? detail
      : (STATUS_MESSAGES[response.status] ??
        (response.status === 422 ? "The request was rejected. Check your query and try again." : "The research service returned an error."));
  return new ApiError(message, response.status);
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

export function fetchProviders(): Promise<ProvidersResponse> {
  return requestJson<ProvidersResponse>("/api/providers");
}

export async function createSession(): Promise<string> {
  const { thread_id } = await requestJson<{ thread_id: string }>("/api/sessions", { method: "POST" });
  return thread_id;
}

export interface ResearchRequestBody {
  thread_id: string;
  query: string;
  provider: string | null;
}

/** POSTs a research turn and calls `onEvent` for each streamed event until the stream ends. */
export async function streamResearch(
  body: ResearchRequestBody,
  onEvent: (event: ResearchEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch("/api/research", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw await toApiError(response);
  if (!response.body) throw new ApiError("This browser cannot read streamed responses.", 0);

  const parser = createSseParser((message) => {
    const event = parseResearchEvent(message);
    if (event) onEvent(event);
  });
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.push(value);
  }
  parser.end();
}
