import type { ReturnTypeOfConversation } from "../types";
import { Avatar } from "../ui/Avatar";
import { InlineNotice } from "../ui/InlineNotice";
import { Icon } from "../ui/Icon";

export const shortDescription: Record<string, string> = { mira: "Warm & easygoing", jules: "Dry wit, soft heart", sam: "Thoughtful & candid" };
export function CharacterChoices({ chat, onChoose }: { chat: ReturnTypeOfConversation; onChoose: (id: string) => void }) {
  return <div className="character-choices">{chat.state?.personas.map((persona) => <button type="button" key={persona.id} className={`character-choice ${chat.state?.persona_id === persona.id ? "is-selected" : ""}`} aria-label={`Talk with ${persona.name}`} aria-pressed={chat.state?.persona_id === persona.id} disabled={!!chat.pending || chat.admitting} onClick={() => onChoose(persona.id)}><Avatar id={persona.id} name={persona.name} /><span className="character-copy"><strong>{persona.name}</strong><span>{shortDescription[persona.id] ?? persona.tagline}</span></span>{chat.state?.persona_id === persona.id && <Icon name="check" size={17} />}</button>)}</div>;
}
export function Preferences({ chat, onChoose }: { chat: ReturnTypeOfConversation; onChoose: (id: string) => void }) {
  const mode = chat.state?.thoughts_display ?? "tap";
  const hours = chat.state?.history.max_retention_hours ?? 72;
  const retention = hours % 24 === 0 && hours >= 24 ? `${hours / 24} days` : `${hours} hours`;
  return <div className="preferences-content"><InlineNotice notice={chat.notice} onReconnect={() => void chat.load()} />
    <section className="preference-section"><span className="eyebrow">A DIFFERENT PERSPECTIVE</span><h3>Your characters</h3><p>Choose who you'd like to spend a little time with.</p><CharacterChoices chat={chat} onChoose={onChoose} /></section>
    <section className="preference-section"><h3>Character asides</h3><p>A small fictional cue from the character, tucked beside a reply. These aren't private model reasoning.</p><fieldset className="display-options" disabled={!!chat.pending}><legend className="sr-only">Character asides display</legend>{([{ value: "tap", title: "Tap to see", description: "Unfold an aside when you're curious." }, { value: "hidden", title: "Hidden", description: "Keep the conversation to spoken replies." }] as const).map((option) => <label className={`display-option ${mode === option.value ? "is-selected" : ""}`} key={option.value}><input type="radio" name="aside-display" value={option.value} checked={mode === option.value} onChange={() => void chat.changeSettings({ thoughts_display: option.value })} /><span><strong>{option.title}</strong><span>{option.description}</span></span></label>)}</fieldset>{chat.pending === "settings" && <p className="preference-status" role="status">Saving your preference…</p>}</section>
    <section className="preference-section"><h3>A conversation that fades</h3><p>Your current conversation stays on this device through refresh and restart. After it ends, longer conversations can be kept longer, up to {retention} from the last activity.</p><p className="secondary-copy">A conversation ends after {chat.state?.history.session_gap_minutes ?? 30} quiet minutes, or when you start a new one. Starting fresh doesn't immediately erase the old transcript.</p></section>
    <section className="preference-section"><h3>{chat.health?.provider === "fake" ? "You're trying demo replies" : "Model connection"}</h3><p>{chat.health?.provider === "fake" ? "A model isn't connected. Replies are examples so you can try the interface and its rhythm." : "Replies use the connected model. Conversation context is sent to its provider; that provider's retention policy applies."}</p><details className="connection-details"><summary>Connection details</summary><dl><div><dt>Provider</dt><dd>{chat.health?.provider ?? "Unavailable"}</dd></div><div><dt>Model</dt><dd>{chat.health?.model ?? "Example replies"}</dd></div></dl></details></section>
    <div className="memory-footnote"><Icon name="leaf" /><p>For now, Chatty has a temporary conversation. A longer-term collection of memories will have its own place here.</p></div>
  </div>;
}
