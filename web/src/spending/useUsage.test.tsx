// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useUsage } from "./useUsage";

const total = { calls: 0, usd: 0, uncached_usd: 0, incomplete: 0, input_tokens: 0, cache_read_tokens: 0, cache_write_tokens: 0, output_tokens: 0 };
const snapshot = (usd: number) => ({ generated_at: "2026-10-16T10:00:00Z", timezone: "Asia/Kolkata", demo: false, overall: { ...total, usd, calls: 1 }, foreground: total, background: { ...total, usd }, by_kind: [], by_character: [], by_model: [], prices: { as_of: "2026-10-16", source: "https://example.test" } });
let server = snapshot(1);
let fail: boolean;
let delayed: (() => void) | null;
let defer: boolean;
class Feed {
  static latest: Feed;
  closed = false;
  listeners = new Map<string, (event: { data: string }) => void>();
  constructor(public url: string) { Feed.latest = this; }
  addEventListener(type: string, callback: (event: { data: string }) => void) { this.listeners.set(type, callback); }
  close() { this.closed = true; }
  emit(type: string, data: unknown) { this.listeners.get(type)?.({ data: JSON.stringify(data) }); }
}
beforeEach(() => {
  server = snapshot(1); fail = false; defer = false; delayed = null;
  vi.stubGlobal("EventSource", Feed);
  vi.stubGlobal("fetch", async (url: string) => {
    const data = structuredClone(server);
    if (defer && url === "/api/usage/summary") await new Promise<void>((resolve) => { delayed = resolve; });
    if (fail) throw new Error("offline");
    if (url === "/api/state") return new Response(JSON.stringify({ session_id: "s", persona_id: "mira", spending: { conversation: data.overall, character: data.overall, all_time: data.overall, today: data.overall, demo: false } }));
    return new Response(JSON.stringify(data));
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("refreshes app and character totals on a background call without another message", async () => {
  const { result, unmount } = renderHook(() => useUsage(true));
  await waitFor(() => expect(result.current.summary?.overall.usd).toBe(1));
  server = snapshot(2);
  await act(async () => Feed.latest.emit("call", { call: { id: 9 }, overall: { all: server.overall, foreground: total, background: server.background, today: total } }));
  await waitFor(() => expect(result.current.summary?.overall.usd).toBe(2));
  expect(result.current.scoped?.spending.conversation.usd).toBe(2);
  expect(result.current.revision).toBeGreaterThan(0);
  unmount(); expect(Feed.latest.closed).toBe(true);
});

it("retains the last known amounts and marks a disconnected feed", async () => {
  const { result } = renderHook(() => useUsage(true));
  await waitFor(() => expect(result.current.summary).toBeTruthy());
  act(() => Feed.latest.emit("error", {}));
  expect(result.current.connection).toBe("reconnecting");
  expect(result.current.summary?.overall.usd).toBe(1);
  fail = true;
  await act(async () => { await result.current.refresh(); });
  expect(result.current.failed).toBe(true);
  expect(result.current.summary?.overall.usd).toBe(1);
});

it("does not let a slow older summary overwrite a newer refresh", async () => {
  const { result } = renderHook(() => useUsage(true));
  await waitFor(() => expect(result.current.summary).toBeTruthy());
  defer = true; let first!: Promise<void>;
  act(() => { first = result.current.refresh(); });
  await waitFor(() => expect(delayed).toBeTypeOf("function"));
  defer = false; server = snapshot(3);
  await act(async () => { await result.current.refresh(); });
  await act(async () => { delayed!(); await first; });
  expect(result.current.summary?.overall.usd).toBe(3);
});
