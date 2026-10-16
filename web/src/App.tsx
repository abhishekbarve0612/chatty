import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type AppState,
  type Health,
  type ThoughtsDisplay,
  endConversation,
  getHealth,
  getState,
  stopTurn,
  streamTurn,
  updateSettings,
} from "./api";
import { type ChatItem, applyEvent, fromStored, replyItem, userItem } from "./chat";
import { ReplyPlayer } from "./player";

interface ActiveTurn {
  turnId: string | null;
  controller: AbortController;
  player: ReplyPlayer;
}

let keySeq = 0;
const nextKey = (prefix: string) => `${prefix}${Date.now()}-${keySeq++}`;

export default function App() {
  const [state, setState] = useState<AppState | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [items, setItems] = useState<ChatItem[]>([]);
  const [typing, setTyping] = useState(false);
  const [replying, setReplying] = useState(false);
  const [draft, setDraft] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const active = useRef<ActiveTurn | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const [s, h] = await Promise.all([getState(), getHealth()]);
      setState(s);
      setHealth(h);
      setItems(fromStored(s.messages));
      setLoadError(null);
    } catch {
      setLoadError("Can't reach the Chatty server. Is it running?");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [items, typing]);

  const send = async (text: string) => {
    const message = text.trim();
    if (!message) return;
    // The server interrupts the current reply; show what was already said right away.
    active.current?.player.flush();

    const userKey = nextKey("u");
    const replyKey = nextKey("r");
    setItems((prev) => [...prev, userItem(userKey, message), replyItem(replyKey)]);
    setDraft("");
    setReplying(true);

    const player = new ReplyPlayer(
      (event) => setItems((prev) => applyEvent(prev, event, replyKey, userKey)),
      setTyping,
    );
    const turn: ActiveTurn = { turnId: null, controller: new AbortController(), player };
    active.current = turn;
    const playing = player.run();

    try {
      for await (const event of streamTurn(message, turn.controller.signal)) {
        if (event.type === "accepted") turn.turnId = event.turn_id;
        player.push(event);
      }
    } catch (err) {
      const aborted = turn.controller.signal.aborted;
      player.push({
        type: aborted ? "stopped" : "error",
        turn_id: turn.turnId ?? "",
        seq: 0,
        code: err instanceof ApiError ? err.code : "network",
        message: err instanceof ApiError ? err.message : "The connection dropped.",
        retryable: true,
      } as never);
    } finally {
      player.close();
      await playing;
      // A reply that was only an emoji reaction leaves no bubble of its own.
      setItems((prev) =>
        prev.filter((i) => i.key !== replyKey || i.bubbles.length || i.thought || i.status === "error"),
      );
      if (active.current === turn) {
        active.current = null;
        setReplying(false);
        setTyping(false);
      }
    }
  };

  const stop = async () => {
    const turn = active.current;
    if (!turn) return;
    turn.player.flush();
    if (turn.turnId) await stopTurn(turn.turnId).catch(() => turn.controller.abort());
    else turn.controller.abort();
  };

  const changeSettings = async (patch: { persona_id?: string; thoughts_display?: ThoughtsDisplay }) => {
    setState(await updateSettings(patch));
  };

  const newConversation = async () => {
    await stop();
    const s = await endConversation();
    setState(s);
    setItems(fromStored(s.messages));
  };

  const persona = state?.personas.find((p) => p.id === state.persona_id);
  const thoughts = state?.thoughts_display ?? "tap";
  const last = items[items.length - 1];
  const showTyping =
    replying && (typing || (last?.role === "assistant" && last.status === "streaming" && !last.bubbles.length && !(thoughts === "tap" && last.thinking)));

  return (
    <div className="app">
      <header className="header">
        <div className="who">
          <div className="avatar" aria-hidden>
            {persona?.name.slice(0, 1) ?? "·"}
          </div>
          <div>
            <div className="name">{persona?.name ?? "Chatty"}</div>
            <div className="tagline">{persona?.tagline ?? ""}</div>
          </div>
        </div>
        <div className="controls">
          {health?.provider === "fake" && (
            <span className="badge" title="No model connected; replies are canned.">
              offline mode
            </span>
          )}
          <label className="field">
            <span className="sr-only">Character</span>
            <select
              value={state?.persona_id ?? ""}
              onChange={(e) => void changeSettings({ persona_id: e.target.value })}
              disabled={!state}
            >
              {state?.personas.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <button
            className="ghost"
            onClick={() => void changeSettings({ thoughts_display: thoughts === "tap" ? "hidden" : "tap" })}
            aria-pressed={thoughts === "tap"}
            title="When the character hesitates, show a 💭 you can tap, or hide it entirely"
            disabled={!state}
          >
            💭 {thoughts === "tap" ? "Tap to see" : "Hidden"}
          </button>
          <button className="ghost" onClick={() => void newConversation()} disabled={!state}>
            New chat
          </button>
        </div>
      </header>

      <main className="messages" aria-live="polite">
        {loadError && <div className="notice error">{loadError}</div>}
        {state && !items.length && (
          <div className="notice">Say hi to {persona?.name}. Conversations fade over time, like real ones.</div>
        )}
        {items.map((item) => (
          <Message key={item.key} item={item} thoughts={thoughts} />
        ))}
        {showTyping && (
          <div className="row assistant">
            <div className="bubble typing" aria-label={`${persona?.name ?? "They"} is typing`}>
              <span />
              <span />
              <span />
            </div>
          </div>
        )}
        <div ref={endRef} />
      </main>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault();
          void send(draft);
        }}
      >
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send(draft);
            }
          }}
          placeholder={`Message ${persona?.name ?? ""}`}
          rows={1}
          aria-label="Message"
          disabled={!state}
        />
        {replying && (
          <button type="button" className="ghost" onClick={() => void stop()}>
            Stop
          </button>
        )}
        <button type="submit" disabled={!draft.trim() || !state}>
          Send
        </button>
      </form>
    </div>
  );
}

function Message({ item, thoughts }: { item: ChatItem; thoughts: ThoughtsDisplay }) {
  const [open, setOpen] = useState(false);
  const showThought = item.role === "assistant" && thoughts === "tap" && (item.thinking || item.thought);

  return (
    <div className={`row ${item.role}`}>
      {showThought && (
        <div className="thought">
          {item.thinking ? (
            <span className="thinking" aria-label="hesitating">
              💭 …
            </span>
          ) : (
            <button className="thought-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
              💭 {open ? <em>{item.thought}</em> : <span className="hint">tap</span>}
            </button>
          )}
        </div>
      )}
      {item.bubbles.map((text, i) => (
        <div key={i} className="bubble">
          {text}
          {item.reaction && i === item.bubbles.length - 1 && <span className="reaction">{item.reaction}</span>}
        </div>
      ))}
      {item.status === "stopped" && item.bubbles.length > 0 && <div className="meta">interrupted</div>}
      {item.status === "error" && <div className="meta error">{item.error ?? "Something went wrong."}</div>}
    </div>
  );
}
