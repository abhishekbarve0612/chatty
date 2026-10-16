export type ThoughtsDisplay = "tap" | "hidden";

export interface PersonaSummary {
  id: string;
  name: string;
  tagline: string;
}

export interface StoredMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  thought: string | null;
  interrupted: boolean;
  created_at: string;
}

export interface AppState {
  session_id: string | null;
  messages: StoredMessage[];
  persona_id: string;
  thoughts_display: ThoughtsDisplay;
  personas: PersonaSummary[];
  max_message_chars: number;
  history: { session_gap_minutes: number; max_retention_hours: number };
}

export interface Health {
  ok: boolean;
  provider: string;
  model: string | null;
}

export type TurnEvent =
  | { type: "accepted"; turn_id: string; seq: number; session_id: string }
  | { type: "thought_delta"; turn_id: string; seq: number; text: string }
  | { type: "thought_done"; turn_id: string; seq: number }
  | { type: "bubble_start"; turn_id: string; seq: number }
  | { type: "text_delta"; turn_id: string; seq: number; text: string }
  | { type: "reaction"; turn_id: string; seq: number; emoji: string }
  | { type: "completed"; turn_id: string; seq: number }
  | { type: "stopped"; turn_id: string; seq: number }
  | {
      type: "error";
      turn_id: string;
      seq: number;
      code: string;
      message: string;
      retryable: boolean;
      discard?: boolean;
    };

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(body.code ?? "http_error", body.message ?? `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

const requestSignal = () => AbortSignal.timeout(15_000);
export const getHealth = () => fetch("/api/health", { signal: requestSignal() }).then((r) => json<Health>(r));
export const getState = () => fetch("/api/state", { signal: requestSignal() }).then((r) => json<AppState>(r));

export const updateSettings = (patch: { persona_id?: string; thoughts_display?: ThoughtsDisplay }) =>
  fetch("/api/settings", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
    signal: requestSignal(),
  }).then((r) => json<AppState>(r));

export const endConversation = () =>
  fetch("/api/conversation/end", { method: "POST", signal: requestSignal() }).then((r) => json<AppState>(r));

export const stopTurn = (turnId: string) =>
  fetch(`/api/turns/${turnId}/stop`, { method: "POST", signal: requestSignal() }).then((r) => json<{ stopped: boolean }>(r));

/** Parses server-sent events from arbitrary text chunks. */
export class SseParser {
  private buffer = "";

  push(chunk: string): TurnEvent[] {
    this.buffer = (this.buffer + chunk).replace(/\r\n/g, "\n");
    const events: TurnEvent[] = [];
    let boundary: number;
    while ((boundary = this.buffer.indexOf("\n\n")) !== -1) {
      const frame = this.buffer.slice(0, boundary);
      this.buffer = this.buffer.slice(boundary + 2);
      const data = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).replace(/^ /, ""))
        .join("\n");
      if (data) events.push(JSON.parse(data) as TurnEvent);
    }
    return events;
  }
}

/** Sends a message and yields the reply's events. Never retries on its own. */
export async function* streamTurn(message: string, signal: AbortSignal): AsyncGenerator<TurnEvent> {
  const response = await fetch("/api/turns", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
    signal,
  });
  if (!response.ok) await json(response);
  if (!response.body) throw new ApiError("stream_ended", "The reply connection ended. Reconnect to check the conversation.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      for (const event of parser.push(decoder.decode(value, { stream: true }))) {
        yield event;
        if (["completed", "stopped", "error"].includes(event.type)) return;
      }
    }
    throw new ApiError("stream_ended", "The connection dropped before the reply finished. Reconnect to check what was saved.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
