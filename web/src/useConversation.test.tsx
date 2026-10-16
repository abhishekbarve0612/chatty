// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useConversation } from "./useConversation";
import type { AppState } from "./api";

const zero = { calls: 0, usd: 0, uncached_usd: 0, incomplete: 0, input_tokens: 0, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 0 };
const noSpending = { conversation: zero, character: zero, today: zero, all_time: zero, demo: false };
const original: AppState = {
  session_id: "old", persona_id: "mira", thoughts_display: "tap",
  messages: [{ id: 1, role: "user", content: "old page", thought: null, interrupted: false, created_at: "2026-10-16T10:00:00Z" }],
  personas: [{ id: "mira", name: "Mira", tagline: "Warm" }, { id: "jules", name: "Jules", tagline: "Dry wit" }],
  max_message_chars: 8000, history: { session_gap_minutes: 30, max_retention_hours: 72 },
  cost_display: "reply", spending: noSpending,
  language: "english", languages: [
    { id: "english", name: "English", description: "Replies in English." },
    { id: "hinglish", name: "Hinglish", description: "Hindi and English mixed, in English letters." },
  ],
};
const json = (value: unknown) => new Response(JSON.stringify(value));
let server: AppState;
let delayed: boolean;
let release: (() => void) | undefined;
let streaming: boolean;
let controller: ReadableStreamDefaultController<Uint8Array>;
let stops: number;
const event = (value: object) => new TextEncoder().encode(`data: ${JSON.stringify({ turn_id: "t", seq: 1, ...value })}\n\n`);
beforeEach(() => {
  server = structuredClone(original); delayed = false; release = undefined; streaming = false; stops = 0;
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url === "/api/health") return json({ ok: true, provider: "fake", model: null });
    if (url === "/api/state") {
      const snapshot = structuredClone(server);
      if (delayed) await new Promise<void>((resolve) => { release = resolve; });
      return json(snapshot);
    }
    if (url === "/api/settings") {
      const patch = JSON.parse(String(init?.body));
      if (patch.persona_id) { server.session_id = null; server.messages = []; }
      server = { ...server, ...patch }; return json(server);
    }
    if (url === "/api/turns") {
      if (streaming) return new Response(new ReadableStream<Uint8Array>({ start(c) { controller = c; c.enqueue(event({ type: "accepted", session_id: "old" })); } }));
      return new Response([event({ type: "accepted", session_id: "new" }), event({ type: "bubble_start" }), event({ type: "text_delta", text: "new reply" }), event({ type: "completed" })].map((v) => new TextDecoder().decode(v)).join(""));
    }
    if (url.includes("/stop")) {
      stops++; controller.enqueue(event({ type: "stopped" })); controller.close(); return json({ stopped: true });
    }
    throw new Error(`Unexpected request ${url}`);
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const ready = async () => {
  const hook = renderHook(useConversation);
  await waitFor(() => expect(hook.result.current.loading).toBe(false)); return hook;
};

it("ignores a reconnect snapshot older than a successful character change", async () => {
  const { result } = await ready(); delayed = true;
  let loading!: Promise<void>;
  act(() => { loading = result.current.load(); });
  await waitFor(() => expect(release).toBeTypeOf("function"));
  await act(async () => { await result.current.changeSettings({ persona_id: "jules" }); });
  await act(async () => { release!(); await loading; });
  expect(result.current.state?.persona_id).toBe("jules");
  expect(result.current.items).toEqual([]);
  expect(result.current.loading).toBe(false);
});

it("reconciles idle expiry discovered while saving an aside preference", async () => {
  const { result } = await ready(); server.session_id = null; server.messages = [];
  await act(async () => { await result.current.changeSettings({ thoughts_display: "hidden" }); });
  expect(result.current.items).toEqual([]);
  await act(async () => { await result.current.send("new page"); });
  expect(result.current.items.flatMap((item) => item.bubbles)).toEqual(["new page", "new reply"]);
});

it("settles an active reply before reconnect replaces its message keys", async () => {
  const { result } = await ready(); streaming = true;
  let sending!: Promise<void>;
  act(() => { sending = result.current.send("a message"); });
  await waitFor(() => expect(result.current.admitting).toBe(false));
  await act(async () => { await result.current.load(); });
  expect(stops).toBe(1);
  expect(result.current.replying).toBe(false);
  expect(result.current.items[0].serverId).toBe(1);
  await act(async () => { await sending; });
});
