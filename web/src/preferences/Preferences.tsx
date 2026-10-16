import { useEffect, useId, useRef } from "react";
import type { ReturnTypeOfConversation } from "../types";
import { Avatar } from "../ui/Avatar";
import { InlineNotice } from "../ui/InlineNotice";
import { Icon } from "../ui/Icon";

export function CharacterChoices({ chat, onChoose }: { chat: ReturnTypeOfConversation; onChoose: (id: string) => void }) {
  return <div className="character-choices">{chat.state?.personas.map((persona) => <button type="button" key={persona.id} className={`character-choice ${chat.state?.persona_id === persona.id ? "is-selected" : ""}`} aria-label={`Talk with ${persona.name}`} aria-pressed={chat.state?.persona_id === persona.id} disabled={!!chat.pending || chat.admitting} onClick={() => onChoose(persona.id)}><Avatar id={persona.id} name={persona.name} /><span className="character-copy"><strong>{persona.name}</strong><span>{persona.tagline}</span></span>{chat.state?.persona_id === persona.id && <Icon name="check" size={17} />}</button>)}</div>;
}
export function Preferences({ chat, onChoose, onOpenSpending }: { chat: ReturnTypeOfConversation; onChoose: (id: string) => void; onOpenSpending?: () => void }) {
  const languageHelp = useId();
  const languageFocus = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (chat.pending === "language") return;
    const control = languageFocus.current;
    languageFocus.current = null;
    if (control?.isConnected && document.activeElement === document.body) control.focus();
  }, [chat.pending]);
  const languages = chat.state?.languages ?? [];
  const mode = chat.state?.thoughts_display ?? "tap";
  const costMode = chat.state?.cost_display ?? "reply";
  const hours = chat.state?.history.max_retention_hours ?? 72;
  const retention = hours % 24 === 0 && hours >= 24 ? `${hours / 24} days` : `${hours} hours`;
  return <div className="preferences-content"><InlineNotice notice={chat.notice} onReconnect={() => void chat.load()} />
    {languages.length > 0 && <section className="preference-section"><h3>Reply language</h3>
      <p id={languageHelp}>A default for every character, starting with the next reply. You can also ask to switch during a chat.</p>
      <fieldset className="display-options" aria-describedby={languageHelp} disabled={!!chat.pending || chat.admitting} aria-busy={chat.pending === "language"}>
        <legend className="sr-only">Reply language</legend>
        {languages.map((language) => <label className={`display-option ${chat.state?.language === language.id ? "is-selected" : ""}`} key={language.id}>
          <input type="radio" name="reply-language" value={language.id} checked={chat.state?.language === language.id} onChange={(event) => { languageFocus.current = event.currentTarget; void chat.changeSettings({ language: language.id }); }} />
          <span><strong>{language.name}</strong><span>{language.description}</span></span>
        </label>)}
      </fieldset>
      <p className="language-save-status" role="status">{chat.pending === "language" ? "Saving reply language…" : ""}</p>
    </section>}
    <section className="preference-section"><span className="eyebrow">A DIFFERENT PERSPECTIVE</span><h3>Your characters</h3><p>Choose who you'd like to spend a little time with.</p><CharacterChoices chat={chat} onChoose={onChoose} /></section>
    <section className="preference-section"><h3>Character asides</h3><p>A small fictional cue from the character, tucked beside a reply. These aren't private model reasoning.</p><fieldset className="display-options" disabled={!!chat.pending}><legend className="sr-only">Character asides display</legend>{([{ value: "tap", title: "Tap to see", description: "Unfold an aside when you're curious." }, { value: "hidden", title: "Hidden", description: "Keep the conversation to spoken replies." }] as const).map((option) => <label className={`display-option ${mode === option.value ? "is-selected" : ""}`} key={option.value}><input type="radio" name="aside-display" value={option.value} checked={mode === option.value} onChange={() => void chat.changeSettings({ thoughts_display: option.value })} /><span><strong>{option.title}</strong><span>{option.description}</span></span></label>)}</fieldset>{chat.pending === "settings" && <p className="preference-status" role="status">Saving your preference…</p>}</section>
    <section className="preference-section"><h3>Costs</h3><p>See what each reply costs, and what you've spent overall. Totals are estimated at list prices and keep counting even when you hide them.</p><fieldset className="display-options" disabled={!!chat.pending}><legend className="sr-only">Cost display</legend>{([{ value: "reply", title: "On every reply", description: "A small price beside each reply that opens its receipt, plus the running total." }, { value: "total", title: "Running total only", description: "Just the total for this page, in the header." }, { value: "off", title: "Off", description: "Hide costs. Open Spending from here any time." }] as const).map((option) => <label className={`display-option ${costMode === option.value ? "is-selected" : ""}`} key={option.value}><input type="radio" name="cost-display" value={option.value} checked={costMode === option.value} onChange={() => void chat.changeSettings({ cost_display: option.value })} /><span><strong>{option.title}</strong><span>{option.description}</span></span></label>)}</fieldset>{onOpenSpending && <button type="button" className="text-link" onClick={onOpenSpending}>Open spending</button>}</section>
    <section className="preference-section"><h3>A conversation that fades</h3><p>Your current conversation stays on this device through refresh and restart. After it ends, longer conversations can be kept longer, up to {retention} from the last activity.</p><p className="secondary-copy">A conversation ends after {chat.state?.history.session_gap_minutes ?? 30} quiet minutes, or when you start a new one. Starting fresh doesn't immediately erase the old transcript.</p></section>
    <section className="preference-section"><h3>{chat.health?.provider === "fake" ? "You're trying demo replies" : "Model connection"}</h3><p>{chat.health?.provider === "fake" ? "A model isn't connected. Replies are examples so you can try the interface and its rhythm." : "Replies use the connected model. Conversation context is sent to its provider; that provider's retention policy applies."}</p><details className="connection-details"><summary>Connection details</summary><dl><div><dt>Provider</dt><dd>{chat.health?.provider ?? "Unavailable"}</dd></div><div><dt>Model</dt><dd>{chat.health?.model ?? "Example replies"}</dd></div></dl></details></section>
    <div className="memory-footnote"><Icon name="leaf" /><p>For now, Chatty has a temporary conversation. A longer-term collection of memories will have its own place here.</p></div>
  </div>;
}
