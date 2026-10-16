import { afterEach, describe, expect, it, vi } from "vitest";
import { SseParser, streamTurn, type StoredMessage, type TurnEvent } from "./api";
import { applyEvent, fromStored, replyItem, userItem } from "./chat";
import { ReplyPlayer } from "./player";

const frame = (e: object) => `event: x\ndata: ${JSON.stringify(e)}\n\n`;

describe("SseParser", () => {
  it("handles CRLF delimiters split between chunks", () => {
    const parser = new SseParser();
    expect(parser.push('data: {"type":"completed","turn_id":"t","seq":1}\r')).toEqual([]);
    expect(parser.push('\n\r')).toEqual([]);
    expect(parser.push('\n')).toEqual([{ type: "completed", turn_id: "t", seq: 1 }]);
  });
  it("reassembles events split at any point, including inside emoji", () => {
    const text = frame({ type: "text_delta", turn_id: "t", seq: 1, text: "こんにちは🙂" }) +
      frame({ type: "completed", turn_id: "t", seq: 2 });
    const bytes = new TextEncoder().encode(text);
    for (const size of [1, 3, 7]) {
      const parser = new SseParser();
      const decoder = new TextDecoder();
      const events: TurnEvent[] = [];
      for (let i = 0; i < bytes.length; i += size) {
        events.push(...parser.push(decoder.decode(bytes.slice(i, i + size), { stream: true })));
      }
      expect(events.map((e) => e.type)).toEqual(["text_delta", "completed"]);
      expect((events[0] as { text: string }).text).toBe("こんにちは🙂");
    }
  });
});

const stored = (id: number, role: "user" | "assistant", content: string, thought: string | null = null): StoredMessage => ({
  id, role, content, thought, interrupted: false, created_at: "",
});

describe("fromStored", () => {
  it("retains real server identity and timestamps for restored messages", () => {
    const items = fromStored([{ ...stored(17, "user", "hello"), created_at: "2026-10-16T10:00:00Z" }]);
    expect(items[0]).toMatchObject({ serverId: 17, createdAt: "2026-10-16T10:00:00Z" });
  });
  it("splits bubbles and turns reactions into tapbacks on the user's message", () => {
    const items = fromStored([
      stored(1, "user", "ok gn"),
      stored(2, "assistant", "<react>🌙</react>"),
      stored(3, "user", "my cat died"),
      stored(4, "assistant", "oh no<split>I'm so sorry", "(gentle.)"),
    ]);
    expect(items).toHaveLength(3);
    expect(items[0].reaction).toBe("🌙");
    expect(items[2].bubbles).toEqual(["oh no", "I'm so sorry"]);
    expect(items[2].thought).toBe("(gentle.)");
  });
});

describe("applyEvent", () => {
  it("builds thought then bubbles, and discards declined partial text", () => {
    let items = [userItem("u", "hi"), replyItem("r")];
    const ev = (e: object) => ({ turn_id: "t", seq: 0, ...e }) as TurnEvent;
    for (const e of [
      ev({ type: "thought_delta", text: "(hm" }),
      ev({ type: "thought_delta", text: ")" }),
      ev({ type: "thought_done" }),
      ev({ type: "bubble_start" }),
      ev({ type: "text_delta", text: "hey" }),
    ]) items = applyEvent(items, e, "r", "u");
    expect(items[1]).toMatchObject({ thought: "(hm)", thinking: false, bubbles: ["hey"] });
    items = applyEvent(items, ev({ type: "error", code: "declined", message: "no", retryable: false, discard: true }), "r", "u");
    expect(items[1]).toMatchObject({ status: "error", bubbles: [], thought: null });
  });
});

describe("streamTurn", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reports a truncated stream instead of silently completing", async () => {
    vi.stubGlobal("fetch", async () => new Response(frame({ type: "accepted", turn_id: "t", seq: 1, session_id: "s" }), {
      headers: { "Content-Type": "text/event-stream" },
    }));
    const events: TurnEvent[] = [];
    await expect(async () => {
      for await (const event of streamTurn("hello", new AbortController().signal)) events.push(event);
    }).rejects.toMatchObject({ code: "stream_ended" });
    expect(events.map((event) => event.type)).toEqual(["accepted"]);
  });
});

describe("ReplyPlayer", () => {
  it("flush skips the pacing pauses but keeps every event in order", async () => {
    const seen: string[] = [];
    const player = new ReplyPlayer((e) => seen.push(e.type), () => {});
    const ev = (type: string) => ({ type, turn_id: "t", seq: 0, text: "x" }) as TurnEvent;
    const run = player.run();
    for (const t of ["thought_done", "bubble_start", "text_delta", "bubble_start", "text_delta", "stopped"]) {
      player.push(ev(t));
    }
    player.flush();
    player.close();
    const started = Date.now();
    await run;
    expect(Date.now() - started).toBeLessThan(200);
    expect(seen).toEqual(["thought_done", "bubble_start", "text_delta", "bubble_start", "text_delta", "stopped"]);
  });
});

describe("costs", () => {
  it("formats small amounts readably and marks lower bounds", async () => {
    const { usd, costLabel } = await import("./spending/format");
    expect(usd(0.0005)).toBe("$0.0005");
    expect(usd(0.01234)).toBe("$0.0123");
    expect(usd(1.239)).toBe("$1.24");
    expect(usd(0.00004)).toBe("<$0.0001");
    const base = { model: "m", input_tokens: 10, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: null, parts_usd: {} };
    expect(costLabel({ ...base, status: "partial", usd: 0.0003 })).toBe("≥ $0.0003");
    expect(costLabel({ ...base, status: "unknown", usd: null })).toBe("Cost unknown");
    expect(costLabel({ ...base, status: "demo", usd: 0 })).toBe("Demo · free");
  });

  it("attaches a reply's cost from its terminal event", () => {
    const cost = { status: "exact" as const, usd: 0.001, model: "m", input_tokens: 1, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 1, parts_usd: {} };
    const items = applyEvent([userItem("u", "hi"), replyItem("r")], { type: "completed", turn_id: "t", seq: 1, cost } as TurnEvent, "r", "u");
    expect(items[1].cost).toEqual(cost);
  });
});
