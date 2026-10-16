# Chatty Phase 0: vibe prototype

Date: 2026-10-16
Status: built. Waiting for a real-model evening test.

Goal: answer "does it feel like texting a friend?" before building memory. This phase covers the speaker, personality, hesitation, conversation texture, and the short-term transcript. It does not include durable memory.

## Scope

| Area | Built |
| --- | --- |
| Speaker | One streaming call per turn through a provider interface. Claude via the Anthropic SDK, plus an offline fake. The stable character sheet is prompt-cached; volatile context (time, gap, notes, hints) comes after the cache breakpoint. History is sent as plain text without thinking blocks, so the app can trim and rebuild context freely. |
| Reply markup | `<pause>…</pause>` hesitation, `<split>` bubbles, and `<react>emoji</react>`. They are parsed incrementally, so tags split across chunks are fine and unknown tags stay literal text. |
| Hesitation | Triggered by the moment: delicate, awkward, emotional, tender, or puzzling messages produce a prompt *hint*, and the model decides. Personality sets the tendency and a pause budget (low 1, medium 2, high 3 per 10 replies). Crisis language switches to careful guidance and a higher effort level. Thoughts are never sent back to the model. |
| Rhythm hints | Closers ("ok gn") invite a reaction. Short messages get short replies. Two question-endings in a row lead to "react instead". Hints are soft; the model can ignore them. |
| Personas | Mira (warm, pause medium), Jules (dry wit, pause low), and Sam (thoughtful and candid, pause high). Each has a voice, quirks, opinions, care style, thought style, and examples. |
| Short-term memory | SQLite holds the current conversation. A conversation ends after 30 quiet minutes or on "New chat". Retention after that depends on depth (light 3 h / medium 24 h / deep 72 h, capped). The next conversation sees a short tail of the previous one while it is retained. A sweeper purges expired transcripts. |
| Time awareness | Local time of day and time since the last chat. The last-seen timestamp is the only thing that outlives transcripts. |
| "On my mind" | A hand-seeded `data/on_my_mind.json` with vivid, hazy, and faint notes, to test callbacks and fuzzy phrasing before automatic recall. |
| Client | React and Vite. Fetch-based SSE parsing; human pacing (a beat after a hesitation, typing pauses between bubbles); interruption and stop, where a flush shows exactly what the server kept; reactions as tapbacks; thoughts toggle (tap/hidden); persona picker; new chat; offline-mode badge. |
| Verification | 38 backend tests, including mocked Anthropic streaming, refusal, and auth error. 4 client tests. A headless-browser run covered the casual reply, hesitation (tap and hidden), reaction, refresh, persona switch, and new chat. |

## Deliberately not in Phase 0

- Durable memory, recall, consolidation, decay, people, canon, and relationship (Phase 1–2).
- Mood and closeness state (Phase 2).
- A mind-map UI and memory controls (Phase 3).
- Multi-tab admission sequences, request-ID dedup, ack-prefix reconciliation, and budgets (Phase 4). One active turn plus "a new turn cancels the old one" covers a single local user.

## Exit checklist

- [ ] Talk to each persona with a real model for an evening, and note what felt off.
- [ ] Compare `claude-opus-5-5` (low effort) against `claude-haiku-5-5` blind, on feel and on time to first word.
- [ ] Tune the persona sheets, hint wording, and pause frequency from those notes.
- [ ] Confirm prompt caching hits (`cache_read_tokens` in the `completed` event) after the first turn.
- [ ] Freeze the prompt layout before Phase 1 adds recall to the volatile block.

## Next: Phase 1 (sleep + store)

1. Consolidation at conversation end, in one or two model calls: transcript → notes (gist and detail), episodes, people, threads, character canon, and relationship updates. It goes through a structured-output schema, is validated, and is applied transactionally (reusing Tasks 3 and 7 of the original plan).
2. Recall on every turn without model calls: FTS5 plus local vectors (`sqlite-vec`, small embedding model), then spreading activation over people, topics, and episodes. The results fill the board that `data/on_my_mind.json` fills today.
3. Size-triggered "earlier today" gist folding for very long conversations.
