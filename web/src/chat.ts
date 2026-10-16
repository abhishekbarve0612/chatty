import type { Cost, StoredMessage, TurnEvent } from "./api";

export type ItemStatus = "done" | "streaming" | "stopped" | "error";

export interface ChatItem {
  key: string;
  serverId?: number;
  createdAt: string;
  role: "user" | "assistant";
  bubbles: string[];
  thought: string | null;
  thinking: boolean;
  /** On a user message: the character's emoji reaction to it. */
  reaction: string | null;
  status: ItemStatus;
  error?: string;
  /** On a reply: what it cost, once known. */
  cost?: Cost | null;
}

const REACT = /<react>(.*?)<\/react>/g;

export function fromStored(messages: StoredMessage[]): ChatItem[] {
  const items: ChatItem[] = [];
  for (const m of messages) {
    if (m.role === "user") {
      items.push({ ...userItem(`m${m.id}`, m.content), serverId: m.id, createdAt: m.created_at });
      continue;
    }
    const reactions = [...m.content.matchAll(REACT)].map((r) => r[1]);
    const lastUser = [...items].reverse().find((i) => i.role === "user");
    if (reactions.length && lastUser) lastUser.reaction = reactions[reactions.length - 1];
    const bubbles = m.content
      .replace(REACT, "")
      .split("<split>")
      .map((b) => b.trim())
      .filter(Boolean);
    if (!bubbles.length && !m.thought && !m.cost) continue;
    items.push({
      key: `m${m.id}`,
      serverId: m.id,
      createdAt: m.created_at,
      role: "assistant",
      bubbles,
      thought: m.thought,
      thinking: false,
      reaction: null,
      status: m.interrupted ? "stopped" : "done",
      cost: m.cost ?? null,
    });
  }
  return items;
}

export function userItem(key: string, text: string): ChatItem {
  return { key, createdAt: new Date().toISOString(), role: "user", bubbles: [text], thought: null, thinking: false, reaction: null, status: "done" };
}

export function replyItem(key: string): ChatItem {
  return { key, createdAt: new Date().toISOString(), role: "assistant", bubbles: [], thought: null, thinking: false, reaction: null, status: "streaming" };
}

/** Applies one reply event. Pure: returns a new list. */
export function applyEvent(items: ChatItem[], event: TurnEvent, replyKey: string, userKey: string): ChatItem[] {
  return items.map((item) => {
    if (event.type === "reaction" && item.key === userKey) return { ...item, reaction: event.emoji };
    if (item.key !== replyKey) return item;
    switch (event.type) {
      case "thought_delta":
        return { ...item, thinking: true, thought: (item.thought ?? "") + event.text };
      case "thought_done":
        return { ...item, thinking: false, thought: item.thought?.trim() || null };
      case "bubble_start":
        return { ...item, bubbles: [...item.bubbles, ""] };
      case "text_delta": {
        const bubbles = item.bubbles.length ? [...item.bubbles] : [""];
        bubbles[bubbles.length - 1] += event.text;
        return { ...item, bubbles };
      }
      case "completed":
        return { ...item, thinking: false, status: "done", cost: event.cost ?? item.cost };
      case "stopped":
        return { ...item, thinking: false, status: "stopped", cost: event.cost ?? item.cost };
      case "error":
        return {
          ...item,
          thinking: false,
          status: "error",
          error: event.message,
          cost: event.cost ?? item.cost,
          bubbles: event.discard ? [] : item.bubbles,
          thought: event.discard ? null : item.thought,
        };
      default:
        return item;
    }
  });
}

/** A human-ish typing pause before a follow-up bubble, longer after a longer text. */
export function bubbleDelay(previousLength: number): number {
  return Math.min(1400, 350 + previousLength * 12);
}

/** The short beat after a visible hesitation, before words start. */
export const THOUGHT_BEAT_MS = 650;
