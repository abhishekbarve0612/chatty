import type { TurnEvent } from "./api";
import { THOUGHT_BEAT_MS, bubbleDelay } from "./chat";

/**
 * Plays one reply's events with human pacing: a beat after a visible hesitation and a
 * short typing pause between bubbles. flush() drops the pauses, so after a stop the
 * screen shows exactly what the server kept.
 */
export class ReplyPlayer {
  private queue: TurnEvent[] = [];
  private wake: (() => void) | null = null;
  private cutSleep: (() => void) | null = null;
  private flushed = false;
  private closed = false;

  constructor(
    private readonly apply: (event: TurnEvent) => void,
    private readonly setTyping: (typing: boolean) => void,
    private readonly options: { skipAsideBeat?: boolean; reducedMotion?: boolean } = {},
  ) {}

  push(event: TurnEvent): void {
    this.queue.push(event);
    this.wake?.();
  }

  close(): void {
    this.closed = true;
    this.wake?.();
  }

  flush(): void {
    this.flushed = true;
    this.cutSleep?.();
  }

  async run(): Promise<void> {
    let bubbles = 0;
    let lastLength = 0;
    for (;;) {
      const event = this.queue.shift();
      if (!event) {
        if (this.closed) return;
        await new Promise<void>((resolve) => (this.wake = resolve));
        this.wake = null;
        continue;
      }
      if (event.type === "bubble_start") {
        if (bubbles > 0) {
          this.setTyping(true);
          await this.sleep(bubbleDelay(lastLength));
          this.setTyping(false);
        }
        bubbles += 1;
        lastLength = 0;
      } else if (event.type === "text_delta") {
        lastLength += event.text.length;
      }
      this.apply(event);
      if (event.type === "thought_done" && !this.options.skipAsideBeat) await this.sleep(THOUGHT_BEAT_MS);
    }
  }

  private sleep(ms: number): Promise<void> {
    if (this.flushed || this.options.reducedMotion) return Promise.resolve();
    return new Promise((resolve) => {
      const timer = setTimeout(done, ms);
      const self = this;
      function done() {
        clearTimeout(timer);
        self.cutSleep = null;
        resolve();
      }
      this.cutSleep = done;
    });
  }
}
