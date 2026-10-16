import { memo, useId, useState } from "react";
import type { ChatItem } from "../chat";
import type { CostDisplay, PersonaSummary, ThoughtsDisplay } from "../api";
import { CostReceipt, CostStamp } from "../spending/CostReceipt";
import { Avatar } from "../ui/Avatar";
import { Icon } from "../ui/Icon";

const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
export const Message = memo(function Message({ item, persona, thoughts, costDisplay = "reply" }: { item: ChatItem; persona: PersonaSummary; thoughts: ThoughtsDisplay; costDisplay?: CostDisplay }) {
  const [open, setOpen] = useState(false);
  const asideId = useId();
  const receiptId = useId();
  const [receipt, setReceipt] = useState(false);
  const time = new Date(item.createdAt);
  const stamp = Number.isNaN(time.getTime()) ? null : timeFormat.format(time);
  const aside = item.role === "assistant" && thoughts === "tap" && (item.thinking || item.thought);
  const cost = item.role === "assistant" && costDisplay === "reply" && item.cost ? item.cost : null;
  if (!item.bubbles.some(Boolean) && !aside && item.status !== "error") {
    // A reply that was only an emoji reaction still has a price.
    return cost ? <div className="reaction-cost"><span>{item.status === "stopped" ? "Reply stopped" : "Receipt"}</span><CostStamp cost={cost} open={receipt} controls={receiptId} onToggle={() => setReceipt(!receipt)} />{receipt && <CostReceipt id={receiptId} cost={cost} />}</div> : null;
  }
  return <article className={`message-group message-${item.role}`} aria-label={item.role === "user" ? "Your message" : `${persona.name}'s reply`}>
    {item.role === "assistant" && <div className="message-identity"><span className="margin-dot" /><Avatar id={persona.id} name={persona.name} /></div>}
    <div className="message-stack"><span className="sr-only">{item.role === "user" ? "You" : persona.name}</span>
      {item.bubbles.filter(Boolean).map((text, index, bubbles) => <div className="note" key={index}>
        <p className="note-text">{text}</p>{index === bubbles.length - 1 && (stamp || cost) && <span className="note-foot">{stamp && <time className="note-time" dateTime={item.createdAt}>{stamp}</time>}{cost && <CostStamp cost={cost} open={receipt} controls={receiptId} onToggle={() => setReceipt(!receipt)} />}</span>}
        {item.reaction && index === bubbles.length - 1 && <span className="reaction-sticker" role="img" aria-label={`${persona.name} reacted ${item.reaction}`}>{item.reaction}</span>}
      </div>)}
      {aside && <div className={`aside ${open ? "aside-open" : ""}`}><button type="button" className="aside-tab" aria-label="A little aside" aria-expanded={open} aria-controls={asideId} disabled={item.thinking} onClick={() => setOpen(!open)}><Icon name="aside" size={18} /><span>{item.thinking ? "A moment…" : "A little aside"}</span><Icon name="chevron" size={16} /></button>{open && item.thought && <p id={asideId} className="aside-content">{item.thought}</p>}</div>}
      {cost && receipt && <CostReceipt id={receiptId} cost={cost} />}
      {item.status === "stopped" && item.bubbles.some(Boolean) && <span className="message-meta">You interrupted this reply.</span>}
      {item.status === "error" && <p className="message-meta message-error">{item.error ?? "This reply couldn't finish. Reconnect to check the conversation."}</p>}
    </div>
  </article>;
});
