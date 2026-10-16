import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useConversation } from "./useConversation";
import { Message } from "./conversation/Message";
import { CharacterChoices, Preferences } from "./preferences/Preferences";
import { Avatar } from "./ui/Avatar";
import { BrandMark, Icon } from "./ui/Icon";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { InlineNotice } from "./ui/InlineNotice";
import { SpendTally } from "./spending/SpendTally";
import { SpendingSheet } from "./spending/SpendingSheet";
import { useUsage, type SpendScope } from "./spending/useUsage";
import { latestTotal } from "./spending/format";

type Panel = "preferences" | "characters" | "spending" | null;
type Confirmation = { kind: "new" } | { kind: "character"; id: string; name: string } | null;

export default function App() {
  const chat = useConversation();
  const [panel, setPanel] = useState<Panel>(null);
  const [spendingScope, setSpendingScope] = useState<SpendScope>("conversation");
  const usage = useUsage(!!chat.state);
  useEffect(() => { if (chat.lastCost) void usage.refresh(); }, [chat.lastCost, usage.refresh]);
  const [confirmation, setConfirmation] = useState<Confirmation>(null);
  const [awayFromBottom, setAwayFromBottom] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true);
  const persona = chat.state?.personas.find((entry) => entry.id === chat.state?.persona_id) ?? { id: "", name: "your character", tagline: "A little space to talk" };
  const scoped = usage.scoped?.session_id === chat.state?.session_id && usage.scoped?.persona_id === persona.id ? usage.scoped?.spending : null;
  const spending = chat.spending ? { ...chat.spending,
    conversation: latestTotal(chat.spending.conversation, scoped?.conversation) ?? chat.spending.conversation,
    character: latestTotal(chat.spending.character, scoped?.character) ?? chat.spending.character,
    all_time: latestTotal(chat.spending.all_time, scoped?.all_time) ?? chat.spending.all_time,
  } : scoped ?? null;
  const thoughts = chat.state?.thoughts_display ?? "tap";
  const costDisplay = chat.state?.cost_display ?? "reply";
  const last = chat.items[chat.items.length - 1];
  const showTyping = chat.replying && (chat.typing || (last?.role === "assistant" && last.status === "streaming" && !last.bubbles.some(Boolean) && !(thoughts === "tap" && last.thinking)));
  const blocked = !chat.state || chat.loading || !!chat.pending;
  const draftLength = Array.from(chat.draft.trim()).length;
  const limit = chat.state?.max_message_chars ?? 8000;

  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && follow.current) element.scrollTop = element.scrollHeight;
  }, [chat.items, showTyping]);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (follow.current) element.scrollTop = element.scrollHeight;
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (input.current) {
      input.current.style.height = "0px";
      input.current.style.height = `${Math.min(160, Math.max(48, input.current.scrollHeight))}px`;
    }
  }, [chat.draft]);
  const jumpToLatest = () => {
    follow.current = true; setAwayFromBottom(false);
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  };
  const chooseCharacter = (id: string) => {
    if (id === persona.id) { if (panel === "characters") setPanel(null); return; }
    const next = chat.state?.personas.find((entry) => entry.id === id);
    if (!next) return;
    chat.clearNotice();
    if (chat.items.length || chat.draft.trim()) setConfirmation({ kind: "character", id, name: next.name });
    else void chat.changeSettings({ persona_id: id }).then((saved) => { if (saved) { setPanel(null); jumpToLatest(); input.current?.focus(); } });
  };
  const startNew = () => {
    chat.clearNotice();
    if (chat.items.length || chat.draft.trim()) setConfirmation({ kind: "new" });
    else { jumpToLatest(); input.current?.focus(); }
  };
  const confirm = async () => {
    if (!confirmation) return;
    const succeeded = confirmation.kind === "new" ? await chat.newConversation() : await chat.changeSettings({ persona_id: confirmation.id });
    if (succeeded) { setConfirmation(null); setPanel(null); jumpToLatest(); }
  };
  const send = () => {
    if (draftLength > limit) return;
    jumpToLatest(); void chat.send(chat.draft); input.current?.focus();
  };
  const pageDate = chat.items.find((item) => item.createdAt)?.createdAt;
  const date = new Date(pageDate || Date.now());
  const dateLabel = Number.isNaN(date.getTime()) ? "This conversation" : new Intl.DateTimeFormat(undefined, { month: "long", day: "numeric" }).format(date);
  const openSpending = (scope: SpendScope = "app") => { chat.clearNotice(); setSpendingScope(scope); setPanel("spending"); };

  return <div className={`app notebook persona-${persona.id}`}>
    <aside className="character-rail" aria-label="Characters">
      <div className="brand"><BrandMark /><div><span className="brand-name">Chatty</span><span className="brand-description">A little space to talk.</span></div></div>
      <div className="rail-section-label">YOUR CHARACTERS</div>
      <CharacterChoices chat={chat} onChoose={chooseCharacter} />
      <div className="rail-divider" />
      <Button type="button" className="rail-new" onClick={startNew} disabled={blocked || chat.admitting}><Icon name="plus" />New conversation</Button>
      <div className="rail-bottom"><p className="rail-note">Good conversations leave<br />little things behind.</p><Button type="button" className="rail-preferences" onClick={() => { chat.clearNotice(); setPanel("preferences"); }}><Icon name="settings" />Preferences</Button></div>
    </aside>
    <section className="conversation-space" aria-label={`Conversation with ${persona.name}`}>
      <header className="conversation-header">
        <button type="button" className="mobile-character" aria-label="Choose character" onClick={() => setPanel("characters")}><Avatar id={persona.id} name={persona.name} size="small" /><span>{persona.name}</span><Icon name="chevron" size={16} /></button>
        <div className="conversation-caption"><span>{persona.name}</span><span className="header-separator">/</span><span>{persona.tagline}</span></div>
        <div className="header-actions"><span className="connection-label">{chat.health?.provider === "fake" ? "Demo replies" : chat.health ? "Model connected" : "Connecting…"}</span><Button type="button" className="header-new" onClick={startNew} aria-label="Start a new conversation" disabled={blocked || chat.admitting}><Icon name="plus" /><span>New conversation</span></Button><Button type="button" className="icon-button header-preferences" aria-label="Open preferences" title="Preferences" onClick={() => { chat.clearNotice(); setPanel("preferences"); }}><Icon name="settings" /></Button></div>
      </header>
      {costDisplay !== "off" && chat.state && <SpendTally spending={spending ? { ...spending, character: latestTotal(spending.character, usage.summary?.by_character.find((row) => row.key === persona.id)) ?? spending.character } : null} summary={usage.summary} personaName={persona.name} lastCost={chat.lastCost} replying={chat.replying} onOpen={openSpending} />}
      <div className="messages" ref={scroller} onScroll={() => {
        const element = scroller.current;
        if (!element) return;
        follow.current = element.scrollHeight - element.scrollTop - element.clientHeight < 96;
        setAwayFromBottom(!follow.current);
      }}>
        <div className={`conversation-page ${!chat.items.length ? "page-empty" : ""}`}>
          {!panel && !confirmation && <InlineNotice notice={chat.notice} onReconnect={() => void chat.load()} />}
          {chat.loading && !chat.state ? <div className="page-loading" role="status"><span className="loading-mark" /><p>Opening your page…</p></div> : !chat.items.length ? <div className="empty-page">
            <span className="empty-kicker">YOUR PAGE WITH {persona.name.toUpperCase()}</span><Avatar id={persona.id} name={persona.name} size="large" /><h1>Start anywhere.</h1><p>A small thing. A long day.<br />Whatever's on your mind.</p><span className="empty-flourish" aria-hidden="true"><Icon name="leaf" size={30} /></span>
          </div> : <><div className="session-marker"><span>{dateLabel}</span><span>A conversation with {persona.name}</span></div><div className="conversation-thread" role="log" aria-label="Messages" aria-live="off">
            {chat.items.map((item) => <Message key={item.key} item={item} persona={persona} thoughts={thoughts} costDisplay={costDisplay} />)}
            {showTyping && <div className="typing-row" role="status" aria-label={`${persona.name} is replying`}><Avatar id={persona.id} name={persona.name} /><div className="typing-note"><span /><span /><span /></div></div>}
          </div></>}
        </div>
      </div>
      <div className="composer-area">
        {awayFromBottom && <Button type="button" className="jump-latest" variant="outline" onClick={jumpToLatest}><Icon name="arrow" size={16} />Jump to latest</Button>}
        <form className="composer" noValidate onSubmit={(event) => { event.preventDefault(); send(); }}>
          <div className={`composer-input ${draftLength > limit ? "is-invalid" : ""}`}><span className="composer-ink" aria-hidden="true"><Icon name="leaf" size={22} /></span><textarea ref={input} value={chat.draft} onChange={(event) => chat.setDraft(event.target.value)} onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) { event.preventDefault(); send(); }
          }} rows={1} aria-label={`Message ${persona.name}`} aria-describedby="composer-help" aria-invalid={draftLength > limit || undefined} placeholder={`Message ${persona.name}…`} disabled={blocked} />
            <Button type="submit" variant="primary" className="send-button" aria-label="Send message" title="Send message" disabled={!chat.draft.trim() || blocked || chat.admitting || draftLength > limit} busy={chat.admitting}>{!chat.admitting && <Icon name="send" size={22} />}</Button>
          </div>
          <div className="composer-stop-slot">{chat.replying && <Button type="button" className="stop-button" aria-label="Stop reply" onClick={() => void chat.stop()}><Icon name="stop" size={18} /><span>Stop</span></Button>}</div>
        </form>
        <div className="composer-help" id="composer-help">{draftLength > limit ? <span className="field-error">Keep your message under {limit.toLocaleString()} characters.</span> : <><span>Enter to send <span aria-hidden="true">·</span> Shift + Enter for a new line</span>{draftLength > limit * 0.8 && <span>{draftLength.toLocaleString()} / {limit.toLocaleString()}</span>}</>}</div>
      </div>
    </section>
    <div className="sr-only" aria-live="polite" aria-atomic="true">{chat.announcement}</div>
    {panel && <Dialog title={panel === "preferences" ? "Preferences" : panel === "spending" ? "Spending" : "Your characters"} sheet className={panel === "spending" ? "dialog-spending" : ""} onClose={() => setPanel(null)} busy={!!chat.pending}>
      {panel === "spending" ? <SpendingSheet spending={spending} personaName={persona.name} personaId={persona.id} personas={chat.state?.personas ?? []} sessionId={chat.state?.session_id ?? null} initialScope={spendingScope} usage={usage} /> : panel === "preferences" ? <Preferences chat={chat} onChoose={chooseCharacter} onOpenSpending={() => openSpending("app")} /> : <><p className="panel-intro">Four different ways to see the day.</p><CharacterChoices chat={chat} onChoose={chooseCharacter} /><InlineNotice notice={chat.notice} onReconnect={() => void chat.load()} /></>}
    </Dialog>}
    {confirmation && <Dialog title={confirmation.kind === "new" ? "Start a new conversation?" : `Talk with ${confirmation.name}?`} onClose={() => setConfirmation(null)} busy={!!chat.pending}>
      <p className="confirmation-copy">{confirmation.kind === "new" ? "This ends your current conversation and opens a fresh page." : `This ends your current conversation with ${persona.name} and starts a new one with ${confirmation.name}.`} {chat.draft.trim() ? "Your unsent draft will be cleared. " : ""}The old local transcript may remain until its retention window ends.</p>
      <InlineNotice notice={chat.notice} onReconnect={() => void chat.load()} />
      <div className="dialog-actions"><Button type="button" onClick={() => setConfirmation(null)} disabled={!!chat.pending}>Keep talking</Button><Button type="button" variant="primary" busy={!!chat.pending} onClick={() => void confirm()}>{confirmation.kind === "new" ? "Start new conversation" : `Start with ${confirmation.name}`}</Button></div>
    </Dialog>}
  </div>;
}
