/** Incremental parser for text/event-stream bodies (the subset the research API emits). */

export interface SseMessage {
  event: string;
  data: string;
}

export interface SseParser {
  push(chunk: string): void;
  /** Flush a final event that was not followed by a blank line. */
  end(): void;
}

export function createSseParser(onMessage: (message: SseMessage) => void): SseParser {
  let buffer = "";
  let event = "message";
  let dataLines: string[] = [];

  const dispatch = () => {
    if (dataLines.length > 0) {
      onMessage({ event, data: dataLines.join("\n") });
    }
    event = "message";
    dataLines = [];
  };

  const processLine = (line: string) => {
    if (line === "") {
      dispatch();
      return;
    }
    if (line.startsWith(":")) return; // comment, e.g. the server's keep-alive heartbeat
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") dataLines.push(value);
  };

  return {
    push(chunk: string) {
      buffer += chunk;
      const lines = buffer.split(/\r\n|\r|\n/);
      // The last piece may be an incomplete line (or a lone "\r" awaiting its "\n").
      buffer = lines.pop() ?? "";
      if (buffer === "" && chunk.endsWith("\r")) buffer = "";
      lines.forEach(processLine);
    },
    end() {
      if (buffer !== "") processLine(buffer);
      buffer = "";
      dispatch();
    },
  };
}
