import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, EMPTY_SPEND_TOTAL, type AppState, type Cost, type Health, type SettingsPatch, type SpendingTotals, endConversation, getHealth, getState, stopTurn, streamTurn, updateSettings } from "./api";
import { applyEvent, fromStored, replyItem, userItem, type ChatItem } from "./chat";
import { ReplyPlayer } from "./player";

interface ActiveTurn {
  turnId: string | null;
  accepted: boolean;
  controller: AbortController;
  player: ReplyPlayer;
}
export interface Notice { message: string; reconnect?: boolean }
let keySequence = 0;

export function useConversation() {
  const [state, setState] = useState<AppState | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [items, setItems] = useState<ChatItem[]>([]);
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [replying, setReplying] = useState(false);
  const [admitting, setAdmitting] = useState(false);
  const [typing, setTyping] = useState(false);
  const [pending, setPending] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [spending, setSpending] = useState<SpendingTotals | null>(null);
  /** The latest reply's cost, for the running tally's "+$…" moment. */
  const [lastCost, setLastCost] = useState<{ cost: Cost; at: number } | null>(null);
  const active = useRef<ActiveTurn | null>(null);
  const mounted = useRef(false);
  const loadingVersion = useRef(0);
  const contentVersion = useRef(0);
  const admission = useRef(false);
  const mutation = useRef(false);

  const load = useCallback(async () => {
    if (mutation.current || admission.current) return;
    const version = ++loadingVersion.current;
    contentVersion.current++;
    setLoading(true);
    const turn = active.current;
    active.current = null;
    setReplying(false); setTyping(false);
    try {
      if (turn) {
        turn.player.flush();
        try { if (turn.turnId) await stopTurn(turn.turnId); }
        finally { turn.controller.abort(); turn.player.close(); }
      }
      if (!mounted.current || version !== loadingVersion.current) return;
      const [nextState, nextHealth] = await Promise.all([getState(), getHealth()]);
      if (!mounted.current || version !== loadingVersion.current) return;
      setState(nextState); setHealth(nextHealth); setItems(fromStored(nextState.messages)); setSpending(nextState.spending ?? null);
      setLastCost(null);
      setNotice(null);
    } catch {
      if (mounted.current && version === loadingVersion.current) setNotice({ message: "Can't reach Chatty. Check that the server is running, then reconnect.", reconnect: true });
    } finally {
      if (mounted.current && version === loadingVersion.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void load();
    return () => {
      mounted.current = false; loadingVersion.current++;
      active.current?.player.flush(); active.current?.controller.abort(); active.current?.player.close();
    };
  }, [load]);

  const send = async (text: string) => {
    const message = text.trim();
    if (!message || !state || admission.current || mutation.current) return;
    if (Array.from(message).length > state.max_message_chars) {
      setNotice({ message: `This message is too long. Keep it under ${state.max_message_chars.toLocaleString()} characters.` }); return;
    }
    admission.current = true; setAdmitting(true); setNotice(null); setAnnouncement("");
    loadingVersion.current++; setLoading(false);
    active.current?.player.flush();
    const key = `${Date.now()}-${keySequence++}`;
    const userKey = `u${key}`, replyKey = `r${key}`;
    const renderingVersion = contentVersion.current;
    setItems((previous) => [...previous, userItem(userKey, message), replyItem(replyKey)]);
    setReplying(true);
    const turn: ActiveTurn = { turnId: null, accepted: false, controller: new AbortController(), player: null! };
    const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    turn.player = new ReplyPlayer(
      (event) => {
        if (!mounted.current) return;
        if (active.current === turn && renderingVersion === contentVersion.current && (event.type === "completed" || event.type === "stopped" || event.type === "error") && event.spending) {
          setSpending(event.spending);
          if (event.cost) setLastCost({ cost: event.cost, at: Date.now() });
        }
        if (renderingVersion === contentVersion.current) setItems((previous) => applyEvent(previous, event, replyKey, userKey));
      },
      (value) => { if (mounted.current && active.current === turn) setTyping(value); },
      { skipAsideBeat: state.thoughts_display === "hidden", reducedMotion },
    );
    active.current = turn;
    const playing = turn.player.run();
    try {
      for await (const event of streamTurn(message, turn.controller.signal)) {
        if (!mounted.current) break;
        if (event.type === "accepted") {
          turn.turnId = event.turn_id; turn.accepted = true;
          if (state.session_id !== event.session_id) {
            setItems((previous) => previous.filter((item) => item.key === userKey || item.key === replyKey));
            setSpending((previous) => previous ? { ...previous, conversation: { ...EMPTY_SPEND_TOTAL } } : previous);
            setLastCost(null);
          }
          setState((previous) => previous ? { ...previous, session_id: event.session_id } : previous);
          setDraft((previous) => previous === text ? "" : previous);
          if (active.current === turn) { admission.current = false; setAdmitting(false); }
        }
        if (turn.turnId && event.turn_id !== turn.turnId) continue;
        turn.player.push(event);
      }
    } catch (error) {
      if (mounted.current) {
        if (!turn.accepted) {
          setItems((previous) => previous.filter((item) => item.key !== userKey && item.key !== replyKey));
          setNotice({ message: error instanceof ApiError ? error.message : "Couldn't confirm your message was sent. Reconnect before sending it again.", reconnect: !(error instanceof ApiError) || error.code === "stream_ended" });
        } else {
          turn.player.push(turn.controller.signal.aborted
            ? { type: "stopped", turn_id: turn.turnId ?? "", seq: 0 }
            : { type: "error", turn_id: turn.turnId ?? "", seq: 0, code: "connection", message: error instanceof ApiError ? error.message : "The connection dropped. Reconnect to check what was saved.", retryable: false });
          if (!turn.controller.signal.aborted && active.current === turn) setNotice({ message: "The reply connection ended. Reconnect to check the conversation before resending.", reconnect: true });
        }
      }
    } finally {
      turn.player.close(); await playing;
      if (mounted.current) {
        setItems((previous) => previous.filter((item) => item.key !== replyKey || item.bubbles.some(Boolean) || item.thought || item.cost || item.status === "error"));
        if (active.current === turn) {
          active.current = null; admission.current = false;
          setAdmitting(false); setReplying(false); setTyping(false);
          setAnnouncement("Reply finished.");
        }
      }
    }
  };

  const stop = async () => {
    const turn = active.current;
    if (!turn) return;
    turn.player.flush();
    if (!turn.turnId) { turn.controller.abort(); return; }
    try { await stopTurn(turn.turnId); }
    catch {
      turn.controller.abort();
      setNotice({ message: "The reply stopped here. Reconnect to check the saved conversation.", reconnect: true });
    }
  };

  const changeSettings = async (patch: SettingsPatch) => {
    if (mutation.current || admission.current) return false;
    mutation.current = true; setPending(patch.language ? "language" : "settings"); setNotice(null);
    loadingVersion.current++; setLoading(false);
    try {
      if (patch.persona_id) await stop();
      const next = await updateSettings(patch);
      if (!mounted.current) return false;
      setState(next); setSpending(next.spending ?? null);
      if (patch.persona_id || next.session_id !== state?.session_id) {
        contentVersion.current++;
        setItems(fromStored(next.messages));
      }
      if (patch.persona_id) { setDraft(""); setLastCost(null); }
      setAnnouncement("Preference saved."); return true;
    } catch (error) {
      if (mounted.current) setNotice({ message: error instanceof ApiError ? error.message : "Couldn't confirm that preference. Reconnect to check the saved setting.", reconnect: !(error instanceof ApiError) });
      return false;
    } finally { mutation.current = false; if (mounted.current) setPending(null); }
  };

  const newConversation = async () => {
    if (mutation.current || admission.current) return false;
    mutation.current = true; setPending("new"); setNotice(null);
    loadingVersion.current++; setLoading(false);
    try {
      await stop(); const next = await endConversation();
      if (!mounted.current) return false;
      contentVersion.current++;
      setState(next); setSpending(next.spending ?? null); setItems(fromStored(next.messages)); setDraft("");
      setLastCost(null);
      setAnnouncement("A new conversation is ready."); return true;
    } catch (error) {
      if (mounted.current) setNotice({ message: error instanceof ApiError ? error.message : "Couldn't confirm the new conversation. Reconnect to check its state.", reconnect: true });
      return false;
    } finally { mutation.current = false; if (mounted.current) setPending(null); }
  };

  return { spending, lastCost, state, health, items, draft, setDraft, loading, replying, admitting, typing, pending, notice, announcement, load, send, stop, changeSettings, newConversation, clearNotice: () => setNotice(null) };
}
