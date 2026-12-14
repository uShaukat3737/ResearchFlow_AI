import { describe, expect, it } from "vitest";
import { createSseParser, type SseMessage } from "./sse";

function collect(chunks: string[]): SseMessage[] {
  const messages: SseMessage[] = [];
  const parser = createSseParser((message) => messages.push(message));
  chunks.forEach((chunk) => parser.push(chunk));
  parser.end();
  return messages;
}

describe("createSseParser", () => {
  it("parses complete events", () => {
    expect(collect(['event: stage\ndata: {"node":"clarity_agent"}\n\n'])).toEqual([
      { event: "stage", data: '{"node":"clarity_agent"}' },
    ]);
  });

  it("reassembles events split across arbitrary chunk boundaries", () => {
    const body = 'event: stage_started\ndata: {"node":"research_agent"}\n\nevent: result\ndata: {"kind":"report"}\n\n';
    const chunks = body.match(/.{1,7}/gs) ?? [];
    expect(collect(chunks).map((m) => m.event)).toEqual(["stage_started", "result"]);
  });

  it("handles CRLF line endings, multi-line data and heartbeat comments", () => {
    const messages = collect([": keep-alive\r\n\r\nevent: error\r\ndata: line one\r\ndata: line two\r\n\r\n"]);
    expect(messages).toEqual([{ event: "error", data: "line one\nline two" }]);
  });

  it("keeps a CRLF pair together when a chunk boundary falls between \\r and \\n", () => {
    const messages = collect(["event: stage\r", '\ndata: {"node":"x"}\r', "\n\r", "\n"]);
    expect(messages).toEqual([{ event: "stage", data: '{"node":"x"}' }]);
  });

  it("flushes a final event without a trailing blank line on end()", () => {
    expect(collect(["event: result\ndata: {}"])).toEqual([{ event: "result", data: "{}" }]);
  });
});
