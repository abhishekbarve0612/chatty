export type ThoughtsDisplay = "tap" | "hidden";
export type CostDisplay = "reply" | "total" | "off";
export type CostStatus = "exact" | "partial" | "unpriced" | "demo" | "unknown";

/** What one model call cost. usd is a lower bound when status is "partial". */
export interface Cost {
  call_id?: number;
  status: CostStatus;
  usd: number | null;
  model: string | null;
  input_tokens: number;
  cache_write_tokens: number;
  cache_read_tokens: number;
  output_tokens: number | null;
  parts_usd: Partial<Record<"input" | "cache_write" | "cache_read" | "output", number>>;
  uncached_usd?: number | null;
}

export interface SpendTotal {
  key?: string | null;
  label?: string;
  calls: number;
  usd: number;
  uncached_usd: number;
  /** Calls whose cost is a lower bound or unknown. */
  incomplete: number;
  input_tokens: number;
  cache_write_tokens: number;
  cache_read_tokens: number;
  output_tokens: number;
  completed?: number;
  stopped?: number;
  failed?: number;
  saved_usd?: number;
  avg_duration_ms?: number | null;
  first_at?: string | null;
  last_at?: string | null;
}

export interface SpendingTotals {
  conversation: SpendTotal;
  character: SpendTotal;
  today: SpendTotal;
  all_time: SpendTotal;
  background?: SpendTotal;
  demo: boolean;
}

export const EMPTY_SPEND_TOTAL: SpendTotal = { calls: 0, usd: 0, uncached_usd: 0, incomplete: 0, input_tokens: 0, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 0 };

export interface UsageSummary {
  generated_at: string;
  timezone: string;
  demo: boolean;
  overall: SpendTotal;
  foreground: SpendTotal;
  background: SpendTotal;
  by_kind: (SpendTotal & { background: boolean; description: string })[];
  by_character: SpendTotal[];
  by_model: SpendTotal[];
  prices: { as_of: string; source: string };
}
export interface UsageCall extends Cost {
  id: number;
  kind: string;
  kind_label: string;
  background: boolean;
  outcome: "completed" | "stopped" | "error" | "declined" | "unrecorded";
  error_code: string | null;
  duration_ms: number | null;
  effort: string | null;
  session_id: string | null;
  persona_id: string | null;
  persona_name: string | null;
  message_id: number | null;
  created_at: string;
}
export interface UsagePage { items: UsageCall[]; next_before_id: number | null }
export interface UsageOverall { all: SpendTotal; foreground: SpendTotal; background: SpendTotal; today: SpendTotal }
export interface UsageFilters {
  session_id?: string;
  persona_id?: string;
  background?: boolean;
  model?: string;
  outcome?: string;
}

export interface SpendCall extends Cost {
  kind: string;
  created_at: string;
  message_id: number | null;
}

export interface SpendingReport {
  totals: SpendingTotals;
  conversation_calls: SpendCall[];
  by_character: SpendTotal[];
  by_kind: SpendTotal[];
  by_model: SpendTotal[];
  prices: { as_of: string; source: string };
}

/** Sent at the end of every reply: its own cost plus the updated running totals. */
export interface Receipt {
  cost?: Cost;
  spending?: SpendingTotals;
}

export interface PersonaSummary {
  id: string;
  name: string;
  tagline: string;
}

export interface LanguageSummary {
  id: string;
  name: string;
  description: string;
}

export interface StoredMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  thought: string | null;
  interrupted: boolean;
  created_at: string;
  cost?: Cost | null;
}

export interface AppState {
  session_id: string | null;
  messages: StoredMessage[];
  persona_id: string;
  thoughts_display: ThoughtsDisplay;
  cost_display: CostDisplay;
  language: string;
  languages: LanguageSummary[];
  spending: SpendingTotals;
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
  | ({ type: "completed"; turn_id: string; seq: number } & Receipt)
  | ({ type: "stopped"; turn_id: string; seq: number } & Receipt)
  | ({
      type: "error";
      turn_id: string;
      seq: number;
      code: string;
      message: string;
      retryable: boolean;
      discard?: boolean;
    } & Receipt);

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
export const getState = (signal?: AbortSignal) => fetch("/api/state", { signal: signal ? AbortSignal.any([signal, requestSignal()]) : requestSignal() }).then((r) => json<AppState>(r));

export const getSpending = () => fetch("/api/spending", { signal: requestSignal() }).then((r) => json<SpendingReport>(r));
export const getUsageSummary = (signal?: AbortSignal) => fetch("/api/usage/summary", { signal: signal ? AbortSignal.any([signal, requestSignal()]) : requestSignal() }).then((r) => json<UsageSummary>(r));
export function usageUrl(filters: UsageFilters, csv = false, before?: number | null) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value !== undefined && value !== "") query.set(key, String(value));
  if (!csv) { query.set("limit", "20"); if (before != null) query.set("before_id", String(before)); }
  return `/api/usage/calls${csv ? ".csv" : ""}?${query}`;
}
export const getUsageCalls = (filters: UsageFilters, before?: number | null, signal?: AbortSignal) => fetch(usageUrl(filters, false, before), { signal: signal ? AbortSignal.any([signal, requestSignal()]) : requestSignal() }).then((r) => json<UsagePage>(r));

export type SettingsPatch = { persona_id?: string; thoughts_display?: ThoughtsDisplay; cost_display?: CostDisplay; language?: string };
export const updateSettings = (patch: SettingsPatch) =>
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
