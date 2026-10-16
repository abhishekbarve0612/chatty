// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SpendingSheet } from "./SpendingSheet";

const total = { calls: 2, usd: 0.02, uncached_usd: 0.03, incomplete: 0, input_tokens: 200, cache_write_tokens: 0, cache_read_tokens: 800, output_tokens: 30 };
const spending = { conversation: total, character: { ...total, usd: 0.07 }, today: total, all_time: { ...total, usd: 0.1 }, demo: false };
const personas = [{ id: "mira", name: "Mira", tagline: "Warm" }, { id: "jules", name: "Jules", tagline: "Dry wit" }, { id: "sam", name: "Sam", tagline: "Thoughtful" }];
const summary = { generated_at: "2026-10-16T10:00:00Z", timezone: "Asia/Kolkata", demo: false, overall: spending.all_time, foreground: { ...total, usd: 0.09 }, background: { ...total, usd: 0.01 }, by_kind: [], by_model: [{ ...total, key: "test-model" }], by_character: [{ ...total, key: "mira", label: "Mira", usd: 0.07 }, { ...total, key: "jules", label: "Jules", usd: 0.03 }], prices: { as_of: "2026-10-16", source: "https://example.test" } };
const call = { id: 2, status: "exact", usd: 0.01, model: "test-model", input_tokens: 100, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 10, parts_usd: { input: 0.005, output: 0.005 }, kind: "reply", kind_label: "Direct reply", background: false, outcome: "completed", duration_ms: 500, persona_id: "mira", persona_name: "Mira", session_id: "s", created_at: "2026-10-16T10:00:00Z", error_code: null, effort: "low", message_id: 1 };
let requests: string[];
let fail: boolean;
let holdOlder: boolean;
let releaseOlder: (() => void) | undefined;
beforeEach(() => {
  requests = []; fail = false; holdOlder = false; releaseOlder = undefined;
  vi.stubGlobal("fetch", async (url: string) => {
    requests.push(url);
    if (fail) throw new Error("offline");
    const before = url.includes("before_id=");
    if (before && holdOlder) await new Promise<void>((resolve) => { releaseOlder = resolve; });
    return new Response(JSON.stringify({ items: [{ ...call, id: before ? 1 : 2 }], next_before_id: before ? null : 2 }));
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const element = (initialScope: "conversation" | "character" | "app" = "conversation", sessionId: string | null = "s", revision = 0) => <SpendingSheet spending={spending} personaName="Mira" personaId="mira" sessionId={sessionId} personas={personas} initialScope={initialScope} usage={{ summary, loading: false, failed: false, connection: "live", revision, refresh: async () => {}, scoped: null }} />;
const show = (scope: "conversation" | "character" | "app" = "conversation", sessionId: string | null = "s") => render(element(scope, sessionId));

it("keeps earlier character totals inspectable after the selectable cast changes", async () => {
  const user = userEvent.setup();
  render(<SpendingSheet spending={spending} personaName="Frieren" personaId="frieren"
    sessionId={null} personas={[{ id: "frieren", name: "Frieren", tagline: "Quiet wonder" }]}
    initialScope="app" usage={{ summary, loading: false, failed: false, connection: "live",
      revision: 0, refresh: async () => {}, scoped: null }} />);
  await user.click(await screen.findByRole("button", { name: "Spending with Mira" }));
  await waitFor(() => expect(requests.at(-1)).toContain("persona_id=mira"));
  expect(screen.getByRole("region", { name: "Time with Mira" })).toBeTruthy();
  expect((screen.getByRole("combobox", { name: "Character" }) as HTMLSelectElement).value).toBe("mira");
  expect(screen.getByRole("link", { name: "Export CSV" }).getAttribute("href")).toContain("persona_id=mira");
});

it("changes scopes and targets a character without changing the conversation", async () => {
  const user = userEvent.setup(); show();
  await screen.findByRole("button", { name: "This conversation" });
  await waitFor(() => expect(requests[0]).toContain("session_id=s"));
  await user.click(screen.getByRole("button", { name: "All time" }));
  await screen.findByRole("region", { name: "Where spending goes" });
  await user.click(screen.getByRole("button", { name: /Spending with Jules/ }));
  await waitFor(() => expect(requests.at(-1)).toContain("persona_id=jules"));
  expect(screen.getByRole("button", { name: "With Jules" }).getAttribute("aria-pressed")).toBe("true");
});

it("applies server filters, pages older calls, and exports the same scope", async () => {
  const user = userEvent.setup(); show("app");
  await screen.findByText("Direct reply");
  await user.selectOptions(screen.getByRole("combobox", { name: "Work type" }), "background");
  await waitFor(() => expect(requests.at(-1)).toContain("background=true"));
  const link = screen.getByRole("link", { name: "Export CSV" });
  expect(link.getAttribute("href")).toContain("background=true");
  await user.click(screen.getByRole("button", { name: "Load older calls" }));
  await waitFor(() => expect(requests.at(-1)).toContain("before_id=2"));
});

it("offers recovery from call-log failure without replacing known totals", async () => {
  fail = true; const user = userEvent.setup(); show();
  await screen.findByText(/Couldn't load calls/);
  expect(screen.getAllByText("$0.0200").length).toBeGreaterThan(0);
  fail = false;
  await user.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByText("Direct reply");
});

it("does not fetch an unscoped log for a conversation that has not started", async () => {
  show("conversation", null);
  await screen.findByText("Your next reply will start this conversation's receipt.");
  expect(requests).toEqual([]);
});

it("retries the first page after a live refresh fails", async () => {
  const user = userEvent.setup(); const view = show("app");
  await screen.findByText("Direct reply");
  fail = true; view.rerender(element("app", "s", 1));
  await screen.findByText(/Couldn't load calls/);
  fail = false; await user.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(requests.at(-1)).not.toContain("before_id="));
});

it("preserves a pending older page when live activity arrives", async () => {
  const user = userEvent.setup(); const view = show("app");
  await screen.findByText("Direct reply"); holdOlder = true;
  await user.click(screen.getByRole("button", { name: "Load older calls" }));
  await waitFor(() => expect(releaseOlder).toBeTypeOf("function"));
  view.rerender(element("app", "s", 1));
  await act(async () => { releaseOlder!(); });
  await waitFor(() => expect(screen.getAllByText("Direct reply").length).toBe(2));
  expect(screen.getByRole("button", { name: "New activity · Refresh calls" })).toBeTruthy();
});
