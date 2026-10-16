// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import type { AppState } from "./api";

const zero = { calls: 0, usd: 0, uncached_usd: 0, incomplete: 0, input_tokens: 0, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 0 };
const noSpending = { conversation: zero, character: zero, today: zero, all_time: zero, demo: false };
const replyCost = { status: "exact" as const, usd: 0.0005, model: "claude-opus-5-5", input_tokens: 40, cache_write_tokens: 0, cache_read_tokens: 900, output_tokens: 12, parts_usd: { input: 0.00016, cache_read: 0.00018, output: 0.00024 }, uncached_usd: 0.0008 };
const spent = { ...zero, calls: 1, usd: 0.0005, uncached_usd: 0.0006, input_tokens: 40, cache_read_tokens: 900, output_tokens: 12 };
const afterReply = { conversation: spent, character: spent, today: spent, all_time: spent, demo: false };
const initial: AppState = {
  session_id: null, messages: [], persona_id: "mira", thoughts_display: "tap",
  personas: [
    { id: "mira", name: "Mira", tagline: "Warm, easygoing" },
    { id: "jules", name: "Jules", tagline: "Dry wit" },
    { id: "sam", name: "Sam", tagline: "Thoughtful and candid" },
  ],
  max_message_chars: 8000, history: { session_gap_minutes: 30, max_retention_hours: 72 },
  cost_display: "reply", spending: noSpending,
  language: "english", languages: [
    { id: "english", name: "English", description: "Replies in English." },
    { id: "hinglish", name: "Hinglish", description: "Hindi and English mixed, in English letters." },
  ],
};
let server: AppState;
let failSettings: boolean;
let failSend: boolean;
let failEnd: boolean;
let failUsage: boolean;
let held: boolean;
let streams: ReadableStreamDefaultController<Uint8Array>[];
let sent: string[];
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
beforeEach(() => {
  server = structuredClone(initial); failSettings = false; failSend = false; failEnd = false; failUsage = false; held = false; streams = []; sent = [];
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
  HTMLElement.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    if (url === "/api/usage/summary" && failUsage) throw new Error("usage offline");
    if (url === "/api/health") return json({ ok: true, provider: "fake", model: null });
    if (url === "/api/state") return json(server);
    if (url === "/api/settings") {
      if (failSettings) return json({ code: "settings_failed", message: "Couldn't save that preference." }, 500);
      const patch = JSON.parse(String(init?.body));
      if (patch.persona_id && patch.persona_id !== server.persona_id) server.messages = [];
      server = { ...server, ...patch };
      return json(server);
    }
    if (url === "/api/conversation/end") {
      if (failEnd) return json({ code: "end_failed", message: "Couldn't start a fresh page." }, 500);
      server.messages = []; server.session_id = null; server.spending = { ...server.spending, conversation: zero }; return json(server);
    }
    if (url === "/api/turns") {
      const { message } = JSON.parse(String(init?.body)); sent.push(message);
      if (failSend) return json({ code: "message_too_long", message: "That message is too long." }, 413);
      if (held) return new Response(new ReadableStream<Uint8Array>({ start(controller) { streams.push(controller); } }), { headers: { "Content-Type": "text/event-stream" } });
      server.spending = afterReply;
      const events = [
        { type: "accepted", session_id: "s" },
        { type: "thought_delta", text: "a gentle moment." },
        { type: "thought_done" }, { type: "bubble_start" },
        { type: "text_delta", text: "I'm listening." }, { type: "completed", cost: replyCost, spending: afterReply },
      ];
      return new Response(events.map((event, i) => `data: ${JSON.stringify({ turn_id: "t", seq: i + 1, ...event })}\n\n`).join(""), {
        headers: { "Content-Type": "text/event-stream" },
      });
    }
    if (url === "/api/spending") return json({ totals: afterReply, conversation_calls: [{ ...replyCost, kind: "reply", created_at: "2026-10-16T10:00:00Z", message_id: 2 }], by_character: [{ ...afterReply.character, key: "mira", label: "Mira" }], by_kind: [{ ...afterReply.character, key: "reply", label: "Replies" }], by_model: [], prices: { as_of: "2026-10-16", source: "https://example.test/pricing" } });
    if (url === "/api/usage/summary") return json({ generated_at: "2026-10-16T10:00:00Z", timezone: "Asia/Kolkata", demo: false, overall: server.spending.all_time, foreground: server.spending.all_time, background: zero, by_character: [{ ...server.spending.character, key: server.persona_id, label: "Mira" }], by_model: [], by_kind: [], prices: { as_of: "2026-10-16", source: "https://example.test/pricing" } });
    if (url.startsWith("/api/usage/calls?")) return json({ items: [{ ...replyCost, id: 1, kind: "reply", kind_label: "Direct reply", background: false, outcome: "completed", persona_id: "mira", persona_name: "Mira", session_id: "s", duration_ms: 500, effort: "low", error_code: null, created_at: "2026-10-16T10:00:00Z", message_id: 2 }], next_before_id: null });
    if (url.includes("/stop")) { if (held) deliver(streams.length - 1, { type: "stopped" }); return json({ stopped: true }); }
    throw new Error(`Unexpected request: ${url}`);
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
function deliver(index: number, event: Record<string, unknown>) {
  streams[index].enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ turn_id: `t${index}`, seq: 1, ...event })}\n\n`));
}

describe("notebook conversation", () => {
  it("saves the server-provided reply language without clearing the conversation or draft", async () => {
    server.session_id = "s";
    server.messages = [{ id: 1, role: "user", content: "keep this conversation", thought: null, interrupted: false, created_at: "2026-10-16T10:00:00Z" }];
    server.languages.push({ id: "future", name: "Another language", description: "An option supplied by the server." });
    const user = userEvent.setup(); const view = render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "keep this draft");
    await user.click(screen.getByRole("button", { name: "Preferences" }));
    const choices = screen.getByRole("group", { name: "Reply language" });
    expect(within(choices).getByRole("radio", { name: /Another language/ })).toBeTruthy();
    await user.click(within(choices).getByRole("radio", { name: /Hinglish/ }));
    await waitFor(() => expect((within(choices).getByRole("radio", { name: /Hinglish/ }) as HTMLInputElement).checked).toBe(true));
    expect(server.language).toBe("hinglish");
    expect(server.session_id).toBe("s");
    await user.click(screen.getByRole("button", { name: "Close Preferences" }));
    expect(screen.getByText("keep this conversation")).toBeTruthy();
    expect((input as HTMLTextAreaElement).value).toBe("keep this draft");
    view.unmount(); render(<App />);
    await screen.findByRole("textbox", { name: "Message Mira" });
    await user.click(screen.getByRole("button", { name: "Preferences" }));
    expect((screen.getByRole("radio", { name: /Hinglish/ }) as HTMLInputElement).checked).toBe(true);
  });

  it("keeps the confirmed language after a failed save and allows retry", async () => {
    failSettings = true; const user = userEvent.setup(); render(<App />);
    await screen.findByRole("textbox", { name: "Message Mira" });
    await user.click(screen.getByRole("button", { name: "Preferences" }));
    await user.click(screen.getByRole("radio", { name: /Hinglish/ }));
    await screen.findByText("Couldn't save that preference.");
    expect((screen.getByRole("radio", { name: /^English/ }) as HTMLInputElement).checked).toBe(true);
    failSettings = false;
    await user.click(screen.getByRole("radio", { name: /Hinglish/ }));
    await waitFor(() => expect((screen.getByRole("radio", { name: /Hinglish/ }) as HTMLInputElement).checked).toBe(true));
    expect(screen.queryByText("Couldn't save that preference.")).toBeNull();
  });

  it("opens preferences without losing the unsent draft and hides unsupported memory actions", async () => {
    const user = userEvent.setup(); render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "something to say");
    await user.click(screen.getByRole("button", { name: "Preferences" }));
    expect(screen.getByRole("dialog", { name: "Preferences" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Forget memory" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Close Preferences" }));
    expect((screen.getByRole("textbox", { name: "Message Mira" }) as HTMLTextAreaElement).value).toBe("something to say");
  });

  it("sends real stream events and expands the optional character aside", async () => {
    const user = userEvent.setup(); render(<App />);
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "today was a lot");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("I'm listening.")).toBeTruthy();
    await user.click(await screen.findByRole("button", { name: "A little aside" }));
    expect(screen.getByText("a gentle moment.")).toBeTruthy();
    expect(sent).toEqual(["today was a lot"]);
  });

  it("preserves the draft when a send is rejected", async () => {
    failSend = true; const user = userEvent.setup(); render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "don't lose this");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText("That message is too long.");
    expect((input as HTMLTextAreaElement).value).toBe("don't lose this");
  });

  it("keeps the confirmed display preference on a settings error", async () => {
    failSettings = true; const user = userEvent.setup(); render(<App />);
    await screen.findByRole("textbox", { name: "Message Mira" });
    await user.click(screen.getByRole("button", { name: "Preferences" }));
    await user.click(screen.getByRole("radio", { name: /Hidden/ }));
    await screen.findByText("Couldn't save that preference.");
    expect((screen.getByRole("radio", { name: /Tap to see/ }) as HTMLInputElement).checked).toBe(true);
  });

  it("requires confirmation before ending a populated conversation to switch characters", async () => {
    server.session_id = "s";
    server.messages = [{ id: 1, role: "user", content: "keep this here", thought: null, interrupted: false, created_at: "2026-10-16T10:00:00Z" }];
    const user = userEvent.setup(); render(<App />);
    await screen.findByText("keep this here");
    await user.click(screen.getByRole("button", { name: /Talk with Jules/ }));
    const dialog = screen.getByRole("dialog", { name: "Talk with Jules?" });
    expect(screen.getByText("keep this here")).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "Start with Jules" }));
    await screen.findByRole("textbox", { name: "Message Jules" });
    expect(screen.queryByText("keep this here")).toBeNull();
  });

  it("does not submit Enter during IME composition", async () => {
    render(<App />); const input = await screen.findByRole("textbox", { name: "Message Mira" });
    fireEvent.change(input, { target: { value: "こんにちは" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    await waitFor(() => expect(sent).toEqual([]));
    expect((input as HTMLTextAreaElement).value).toBe("こんにちは");
  });

  it("counts emoji the same way as the backend character limit", async () => {
    server.max_message_chars = 2;
    render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    fireEvent.change(input, { target: { value: "🙂🙂" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(sent).toEqual(["🙂🙂"]));
  });

  it("starts a fresh page when the server opens a new idle session", async () => {
    server.session_id = "expired-session";
    server.messages = [{ id: 1, role: "user", content: "yesterday's page", thought: null, interrupted: false, created_at: "2026-10-15T10:00:00Z" }];
    const user = userEvent.setup(); render(<App />);
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "a new day");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText("I'm listening.");
    expect(screen.queryByText("yesterday's page")).toBeNull();
    expect(screen.getByText("a new day")).toBeTruthy();
  });

  it("keeps an interrupted partial reply and leaves the composer ready", async () => {
    held = true; const user = userEvent.setup(); render(<App />);
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "tell me more");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    deliver(0, { type: "accepted", session_id: "s" });
    deliver(0, { type: "bubble_start" }); deliver(0, { type: "text_delta", text: "a partial reply" });
    await screen.findByText("a partial reply");
    await user.click(screen.getByRole("button", { name: "Stop reply" }));
    await screen.findByText("You interrupted this reply.");
    expect(screen.getByText("a partial reply")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Stop reply" })).toBeNull();
    await user.type(screen.getByRole("textbox", { name: "Message Mira" }), "next thought");
    expect((screen.getByRole("button", { name: "Send message" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("does not let a superseded reply clear the active reply state", async () => {
    held = true; const user = userEvent.setup(); render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "first thought"); await user.click(screen.getByRole("button", { name: "Send message" }));
    deliver(0, { type: "accepted", session_id: "s" });
    await waitFor(() => expect((input as HTMLTextAreaElement).value).toBe(""));
    await user.type(input, "second thought"); await user.click(screen.getByRole("button", { name: "Send message" }));
    deliver(1, { type: "accepted", session_id: "s" }); deliver(0, { type: "stopped" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop reply" })).toBeTruthy());
    deliver(1, { type: "bubble_start" }); deliver(1, { type: "text_delta", text: "the new reply" }); deliver(1, { type: "completed" });
    await screen.findByText("the new reply");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop reply" })).toBeNull());
    expect(sent).toEqual(["first thought", "second thought"]);
  });

  it("preserves the conversation and draft when starting a new page fails", async () => {
    failEnd = true; server.session_id = "s";
    server.messages = [{ id: 1, role: "user", content: "keep this page", thought: null, interrupted: false, created_at: "2026-10-16T10:00:00Z" }];
    const user = userEvent.setup(); render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "keep this draft");
    await user.click(screen.getByRole("button", { name: "Start a new conversation" }));
    await user.click(screen.getByRole("button", { name: "Start new conversation" }));
    await screen.findByText("Couldn't start a fresh page.");
    expect(screen.getByText("keep this page")).toBeTruthy();
    expect((input as HTMLTextAreaElement).value).toBe("keep this draft");
  });

  it("ends each reply with its price, a receipt, and an updated running total", async () => {
    const user = userEvent.setup(); render(<App />);
    expect((await screen.findByRole("button", { name: /This conversation has cost \$0\. Open spending/ }))).toBeTruthy();
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "hello");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    const stamp = await screen.findByRole("button", { name: /This reply cost \$0\.0005/ });
    await user.click(stamp);
    const receipt = screen.getByRole("group", { name: "Reply receipt" });
    expect(within(receipt).getByText("Remembered context")).toBeTruthy();
    expect(within(receipt).getByText("900 tok")).toBeTruthy();
    expect(within(receipt).getByText(/Caching saved \$0\.0003/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /This conversation has cost \$0\.0005/ }));
    const sheet = await screen.findByRole("dialog", { name: "Spending" });
    expect(await within(sheet).findByText("Direct reply")).toBeTruthy();
    expect(within(sheet).getByRole("group", { name: "Spending scope" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /With Mira has cost \$0\.0005/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /All time has cost \$0\.0005/ })).toBeTruthy();
  });

  it("can hide per-reply prices or all costs", async () => {
    server = { ...server, cost_display: "off" };
    const user = userEvent.setup(); render(<App />);
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "hello");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText("I'm listening.");
    expect(screen.queryByRole("button", { name: /This reply cost/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Open spending/ })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Preferences" }));
    await user.click(screen.getByRole("radio", { name: /Running total only/ }));
    await user.click(screen.getByRole("button", { name: "Close Preferences" }));
    expect(await screen.findByRole("button", { name: /This conversation has cost.*Open spending/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /This reply cost/ })).toBeNull();
  });

  it("does not carry the last-reply increment into a fresh conversation", async () => {
    const user = userEvent.setup(); render(<App />);
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "hello");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText("Last reply");
    await user.click(screen.getByRole("button", { name: "Start a new conversation" }));
    await user.click(screen.getByRole("button", { name: "Start new conversation" }));
    await screen.findByText("Start anywhere.");
    expect(screen.queryByText("Last reply")).toBeNull();
  });

  it("keeps newer receipt totals visible when the summary refresh fails", async () => {
    const user = userEvent.setup(); render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "hello"); failUsage = true;
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByRole("button", { name: /This reply cost \$0\.0005/ });
    expect(screen.getByRole("button", { name: /With Mira has cost \$0\.0005/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /All time has cost \$0\.0005/ })).toBeTruthy();
  });

  it("resets the conversation tally when an idle session rolls over before its reply finishes", async () => {
    held = true; server.session_id = "expired"; server.spending = afterReply;
    server.messages = [{ id: 1, role: "user", content: "old session", thought: null, interrupted: false, created_at: "2026-10-16T10:00:00Z" }];
    const user = userEvent.setup(); render(<App />);
    await user.type(await screen.findByRole("textbox", { name: "Message Mira" }), "new session");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    deliver(0, { type: "accepted", session_id: "new" });
    await screen.findByRole("button", { name: /This conversation has cost \$0\. Open spending/ });
    deliver(0, { type: "stopped" });
  });

  it("ignores an older interrupted turn's totals after the newer receipt finishes", async () => {
    held = true; const user = userEvent.setup(); render(<App />);
    const input = await screen.findByRole("textbox", { name: "Message Mira" });
    await user.type(input, "first message"); await user.click(screen.getByRole("button", { name: "Send message" }));
    deliver(0, { type: "accepted", session_id: "s" });
    await waitFor(() => expect((input as HTMLTextAreaElement).value).toBe(""));
    await user.type(input, "second message"); await user.click(screen.getByRole("button", { name: "Send message" }));
    deliver(1, { type: "accepted", session_id: "s" });
    deliver(1, { type: "bubble_start" }); deliver(1, { type: "text_delta", text: "newest reply" });
    const newer = Object.fromEntries(Object.entries(afterReply).map(([key, value]) => [key, typeof value === "object" ? { ...value, calls: 2, usd: 0.001 } : value]));
    deliver(1, { type: "completed", cost: replyCost, spending: newer });
    await screen.findByRole("button", { name: /This conversation has cost \$0\.0010/ });
    deliver(0, { type: "stopped", cost: replyCost, spending: afterReply });
    await waitFor(() => expect(screen.getAllByRole("button", { name: /This reply cost/ }).length).toBe(2));
    expect(screen.getByRole("button", { name: /This conversation has cost \$0\.0010/ })).toBeTruthy();
  });
});
