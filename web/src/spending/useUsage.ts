import { useCallback, useEffect, useRef, useState } from "react";
import { getState, getUsageSummary, type AppState, type UsageSummary } from "../api";

export type SpendScope = "conversation" | "character" | "app";

/** One subscription for all spending surfaces; each update re-reads server totals. */
export function useUsage(enabled: boolean) {
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [scoped, setScoped] = useState<Pick<AppState, "session_id" | "persona_id" | "spending"> | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [connection, setConnection] = useState<"connecting" | "live" | "reconnecting" | "unavailable">("connecting");
  const [revision, setRevision] = useState(0);
  const version = useRef(0);
  const mounted = useRef(false);
  const request = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    if (!enabled || !mounted.current) return;
    const current = ++version.current;
    request.current?.abort();
    const controller = new AbortController(); request.current = controller;
    setLoading(true);
    try {
      const [global, local] = await Promise.allSettled([getUsageSummary(controller.signal), getState(controller.signal)]);
      if (mounted.current && current === version.current) {
        if (global.status === "fulfilled") setSummary(global.value);
        if (local.status === "fulfilled") setScoped({ session_id: local.value.session_id, persona_id: local.value.persona_id, spending: local.value.spending });
        setFailed(global.status === "rejected" || local.status === "rejected");
      }
    } catch {
      if (mounted.current && current === version.current && !controller.signal.aborted) setFailed(true);
    } finally {
      if (mounted.current && current === version.current) setLoading(false);
    }
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return;
    mounted.current = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const updated = () => {
      version.current++; // A GET started before this event is already obsolete.
      setRevision((previous) => previous + 1);
      clearTimeout(timer); timer = setTimeout(() => void refresh(), 150);
    };
    void refresh();
    const feed = typeof EventSource === "undefined" ? null : new EventSource("/api/usage/stream");
    if (!feed) setConnection("unavailable");
    const received = (event: Event) => {
      try { JSON.parse((event as MessageEvent<string>).data); }
      catch { setFailed(true); updated(); return; }
      setConnection("live"); updated();
    };
    feed?.addEventListener("overall", received);
    feed?.addEventListener("call", received);
    feed?.addEventListener("error", () => setConnection("reconnecting"));
    const onVisible = () => { if (document.visibilityState === "visible") updated(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      mounted.current = false; version.current++;
      clearTimeout(timer); request.current?.abort(); feed?.close();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [enabled, refresh]);

  return { summary, scoped, failed, loading, connection, revision, refresh };
}
