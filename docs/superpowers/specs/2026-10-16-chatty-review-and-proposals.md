# Chatty: plan review and proposals

Date: 2026-10-16
Status: **accepted 2026-10-16**, with the decisions recorded in section 14. Where this document and the [design spec](2026-10-16-chatty-design.md) disagree, this document wins. The build order in section 10 replaces the task order of the [original implementation plan](../plans/2026-10-16-chatty-implementation.md), whose test lists move into Phases 1 and 4. Phase 0 is planned in [2026-10-16-chatty-phase0.md](../plans/2026-10-16-chatty-phase0.md).

## 1. The vision, restated

Chatty should feel like a friend, not an oracle. It doesn't remember everything word for word. It keeps a loose mental map of what matters. It answers right away, without visible effort. Recall is associative, sometimes late, sometimes fuzzy, and the character says so naturally ("wait, wasn't your interview this week?"). It slows down and visibly hesitates only when a moment is delicate, the way a person might think "should I say this?" before speaking. It has its own personality, mood, and opinions, so the relationship goes both ways.

Five principles follow from that. Every proposal below is checked against them:

1. **Gist over transcript.** Remember the meaning and the feeling. Let details fade.
2. **Recall is associative and imperfect, and honest about it.** Confidence shows up in the wording.
3. **Fast by default; careful only when it matters, and then visibly.**
4. **Two-way relationship.** The character has a mood and opinions, and it remembers what it has said about itself.
5. **Restraint beats cleverness.** Most memories go unused in most turns. Not every reply ends with a question.

## 2. What the current plan gets right (keep these)

- **The speaker never waits on memory.** This is the foundation of "instantaneous" and the most important decision in the spec.
- **Condensed notes, not transcripts,** as durable memory.
- **Late recall only affects the next turn.** This is accidentally very human (see 4.4).
- **Unfinished threads with dates and no invented outcomes.** This is the single best "friend" feature in the plan.
- **Origin tracking** (user-reported / fictional / inferred), with inferred notes kept out of factual callbacks.
- **A topic/episode graph rather than a strict tree.** It is the right skeleton for a "mind map".
- **Hard budgets and user control** over memory: edit, forget, disable.
- **A question-rate heuristic** without a classifier call.

## 3. Gaps between the plan and the vision

| # | Gap | Why it matters for "feels human" |
| --- | --- | --- |
| G1 | **Memory is a database, not a mind.** Every note stays equally crisp forever. There is no strength, decay, reinforcement, emotional weight, or confidence. | The bot recalls a trivial detail from 3 months ago as precisely as yesterday's big news. That reads as "reading a file", and it can be creepy. |
| G2 | **The character has no self-memory.** If it improvises "I grew up near the sea", nothing keeps that. | Self-contradiction is the fastest way to break the illusion in companion apps. |
| G3 | **No inner state:** no mood, energy, or closeness/familiarity. | Every session starts at the same emotional baseline. Day 1 and day 100 feel identical. |
| G4 | **The "think before I speak" mode is missing.** The spec doesn't mention it. | It is one of your core asks. |
| G5 | **Short-term memory is too short.** A page refresh wipes the current conversation. | People remember today's chat almost verbatim. The *overnight* turns it into gist. Losing the chat on refresh feels broken, not human. |
| G6 | **Extraction mid-conversation** (every 8 exchanges or 30 s idle) | This is note-taking during a chat. 30 s pauses happen constantly in texting, so it would fire often. It costs more and is less human than consolidating once the conversation is over. |
| G7 | **Recall is lexical only (FTS5).** | It misses exactly the associative jumps that make recall feel human, such as "that thing tomorrow" ↔ "interview". Local embeddings are cheap now. |
| G8 | **People aren't first-class.** | Friends remember *the people in your life* ("how's Priya doing?"). Topics and episodes alone don't capture that well. |
| G9 | **The build order is plumbing first.** Tasks 1–5 cover request-sequence high-water marks, multi-tab conflicts, and ack-prefix reconciliation, all before you can tell whether it *feels* right. | High risk of polishing the wrong product. The core hypothesis is "does it feel like a friend?". Test that in week 1. |
| G10 | **No wellbeing or honesty guardrails.** | Companion apps meet grief, crisis, and dependency. The careful mode (section 5) is the natural place for this. |

## 4. Proposed architecture: two speeds and a night's sleep

```
                 every turn (user-visible)                       background (never blocks a reply)
 user msg ──► L1 SPEAK ─────────────────► streamed reply      L2 ASSOCIATE  (every turn, no LLM, <150 ms)
               │  one streaming call                              hybrid search + spreading activation
               │  self-gated <pause> when delicate                  └─► "on my mind" board for NEXT turn
               │                                               L3 NOTICE     (every turn, heuristics, no LLM)
               │                                                  mood drift, question rate, thread due,
               │                                                  callback-used detection
               ▼
         short-term memory (today's session, in context)
               │
     session ends (idle ≥ ~30 min, or tab closed + timeout)
               ▼
         L4 SLEEP / CONSOLIDATE (1–2 LLM calls per session)
            transcript → episodes, people, threads, character canon,
            relationship update, decay + gist-fading pass
            then the raw transcript is discarded
               │
     next visit after a gap
               ▼
         L5 WAKE (no LLM, or one small optional call)
            seed mood, pick ≤ 1 due thread, optional "life beat" for the character
```

How this maps onto the existing plan:

- **L1** is the existing speaker, plus the hesitation protocol (section 5) and multi-bubble output (section 7).
- **L2** is the existing recall worker, upgraded with vectors, people nodes, activation, and vividness (section 4.x).
- **L3** is the existing rhythm heuristics, plus mood drift.
- **L4** *replaces* the 8-exchange / 30 s extraction trigger. That is cheaper (about one consolidation per session instead of many) and more human.
- **L5** is new and mostly free.

**Overflow rule.** If a single session grows past the recent-context budget, the oldest part is folded into a one-paragraph "earlier today" gist. That is one small call, triggered by size and not by time. The speaker sees the gist plus the recent turns.

### 4.1 Memory strength and forgetting

Add `strength`, `salience` (emotional weight, 0–1), `recall_count`, `last_recalled_at`, and `pinned` to notes.

- **Activation** decays with time. Recall and emotional weight slow the decay (the spacing effect):
  `activation = strength × exp(−Δt / τ)`, where `τ = τ₀ × (1 + recall_count) × (1 + 2·salience)`.
- **Retrieval score** = relevance × activation, plus bonuses for unresolved threads and dates that are due.
- **Faded memories** (activation below a threshold) are never brought up unprompted. A strong direct cue can still retrieve them, which leads to "oh right, you did mention that!", exactly like a person.
- **Decay never deletes.** Deletion is only ever an explicit user action. Pinned items, user boundaries ("don't bring up my dad"), and explicit "remember this" requests don't decay.

### 4.2 The gist ladder (details fade, meaning stays)

Each note keeps `detail` and `gist`. During L4, old notes that have not been recalled get compressed by one rung, in a bounded batch:

- *Day 1:* "Interview at Razorpay on Thursday, backend role; worried about the system-design round."
- *Week 3:* "Had a fintech job interview; was nervous about system design."
- *Month 4:* "Was job-hunting last autumn."

Recalling a memory and talking about it again refreshes it (reconsolidation). As a side benefit for privacy, the detail genuinely disappears over time.

### 4.3 Confidence shows up in the wording

Each board item carries a vividness tag derived from activation and from how old its gist rung is. The speaker prompt says how to use each one:

| Tag | Behavior | Example |
| --- | --- | --- |
| vivid | Can reference it specifically | "How'd the Razorpay interview go?" |
| hazy | Reference it loosely, or check | "Wasn't there an interview thing this week?" |
| faint | Never unprompted; recognize it if the user raises it | "Oh yeah, I think you mentioned that." |

The character is also allowed to say "remind me?" People ask that.

### 4.4 Late recall as a feature ("oh wait…")

The spec already applies recall results to the *next* turn. Lean into that. When a strong memory surfaces late, the next reply can open naturally with "oh, that reminds me…". Cap it at roughly once per 6 turns so it stays charming.

### 4.5 Associative recall (still no LLM, still <150 ms)

- **Hybrid search:** FTS5 plus vectors through `sqlite-vec`, with a small local embedding model (MiniLM/BGE-small class), so memory text never leaves the machine for embeddings.
- **Spreading activation over the graph:** a hit on a person, topic, or episode spreads a decaying boost one or two hops to the notes it links to. This is the "mind map" behaving like one.
- This replaces "measure misses before adding embeddings". The misses are predictable, and the cost is small.

### 4.6 People and things as nodes

Add `person` (name, aliases, relation to the user) and, later, `place`, `pet`, and `project`. Episodes link to people. "How's Priya?" then recalls through the person node even when no topic matches.

### 4.7 Character canon (self-memory)

This is a separate store for what the character has said about itself: self-facts, opinions, preferences, promises ("I'll ask you how it went!"), and life beats.

- L4 extracts it with origin `character_said`.
- Relevant canon goes into the speaker prompt.
- Canon never edits the base character definition (the spec's rule stays). It accumulates beside it, and you can view and edit it.

### 4.8 Relationship memory

A small per-relationship record holds:

- closeness level
- nicknames and running jokes
- how the user likes support (venting or advice)
- tread-carefully topics and explicit boundaries

It gets updated in L4. It is the cheapest high-impact way to make day 100 feel different from day 1.

## 5. Fast vs careful: the hesitation mode

**Default:** one streaming call, no reasoning, no thinking tokens.

**Gate:** the speaker decides for itself. The system prompt allows a reply to *start* with
`<pause>one or two sentences of in-character inner thought</pause>`. This is allowed only when the moment is delicate:

- grief, conflict, or a confession
- an honest-opinion request about something personal
- a joke that could land badly
- the character about to disagree

**Display:** the UI shows a short beat, then the thought in faint italics above the reply, collapsible. A user setting controls it: show / hide / show on tap.

**Voice, not analysis.** The thought is in character and short. Example:

> *(oof. they're really hurting. don't try to fix it, just be here.)*

not "The user appears distressed; I should consider…". It also fits the persona. A thoughtful, candid, Anthropic-style character might think *(careful, I don't actually know that, I should say so)*.

**Why self-gating instead of a classifier call:**

- A pre-classifier either adds latency to every turn or runs on stale context.
- Self-gating costs about 20–40 tokens, and only on turns where it fires.
- A cheap heuristic pre-gate (loss/crisis keywords, a long message, a sharp negative turn) can add a prompt *hint* ("this may be a moment to slow down"). It never forces a second call.

**Escalation path.** Rare, heavy signals (self-harm, crisis) route to a careful path: a stronger model and/or extended thinking, plus safety guidance (section 11). Hidden analytic reasoning is fine there, but what the user sees is still a human-sounding hesitation, not a chain-of-thought dump.

**Budget.** Aim for a pause on fewer than ~10% of turns. L3 counts them and adds a hint if the rate creeps up.

Native provider "extended thinking" is a poor fit for the *visible* thought. It is analytic, slower, and not in the character's voice. Use the explicit tag for display.

## 6. A character that lives

- **A richer character sheet:**
  - core values
  - humor style
  - speech tics
  - opinions, with how strongly they're held
  - flaws and things it's bad at
  - favorite topics
  - how it shows care
  - boundaries
  - **5–10 example exchanges** (the strongest steering lever)
- **Starter presets**, each with a candid, thoughtful voice:
  - warm older sibling
  - dry-witted friend
  - curious nerd
  - calm, honest "will tell you what it actually thinks"
- **Mood:** valence, energy, and a one-line mood note. L3 drifts it a little per turn (mild mirroring of the user's affect), and it decays back to the persona's baseline. L5 seeds it on return. It goes into the prompt as one line.
- **Closeness:** grows with sessions and mutual self-disclosure. It gates behavior: an acquaintance is polite and makes few callbacks; a friend teases, uses inside jokes, and brings up older memories. This prevents creepy early intimacy.
- **Opinions that can change slowly**, recorded in canon. The character can disagree and stay consistent.
- **Lazy "life beats" (v1.5):** on return after a gap of a day or more, one small cached call may produce 0–1 small happenings that are consistent with canon ("finally finished that book you recommended"). They are mentioned only if natural, can be switched off, and are never framed as real-world claims. This is *not* an autonomous life simulation.

## 7. Conversation texture (cheap, high impact)

- **Multi-bubble replies.** The speaker can split its reply with a delimiter. The UI shows a typing indicator between bubbles, with a short delay proportional to length (capped). People text in bursts.
- **Reaction-only replies.** For closers like "ok gn" or "lol", the reply can be just a reaction (a tapback emoji) or a two-word reply.
- **Length mirroring.** A short message gets a short reply. Keep the 160-token ceiling.
- **Time awareness.** Give the speaker the local time and day, plus the time since the last chat ("it's been a while!"). This is one line, essentially free, and very human.
- **Natural openings.** On return: at most one due thread, or just "hey! how's it going". Never a memory dump.
- **"What do you remember about me?"** gets an in-character answer from the top-activation gists, fuzzy where they are fuzzy. The exact view lives in the UI (section 8).
- **Later:** an optional double text in an open session ("oh also—"), triggered by a strong late recall. Off by default.

## 8. Memory UI: "their mind"

- **Mind-map view:** people, topics, and episodes as nodes. Size shows strength and opacity shows fade. Click a node to see its gist and detail, then edit, pin, or forget it. This is the most distinctive visual in the product, and it builds trust. Ship a plain list view first and add the graph second.
- **Threads timeline:** upcoming, ready, resolved.
- **"Why did you bring that up?"** A per-message affordance, hidden by default, that shows which memory or canon item the reply used.

## 9. Simplify, cut, or defer in the current plan

| Item | Proposal |
| --- | --- |
| Multi-tab admission, request-sequence high-water marks, rejection of evicted requests | **Defer.** For a single local user, "one active turn; a new turn cancels the old one; the client sends a turn ID" is enough. Revisit before any multi-user hosting. |
| Ack-prefix reconciliation | **Keep, simplified.** On stop, the client sends the rendered character count, and the server keeps that prefix. |
| 8-exchange / 30 s extraction trigger | **Replace** with L4 consolidation at session end, plus the size-triggered overflow gist. |
| Accrual-based budget formulas (15 attempts per 100 exchanges, etc.) | **Replace** with simple caps: consolidations per day, background tokens per day, and one retry. They are easier to reason about and to show in diagnostics. |
| "Transcript resets on refresh; messages never persisted" | **Reconsider.** Keep the current session's transcript in a short-term store (an SQLite table with a TTL, at most 24 h) and delete it right after consolidation. Offer a "RAM-only" privacy mode. Keep the no-raw-content rule for logs, diagnostics, and job payloads. |
| Embeddings deferred | **Add now** (local, via `sqlite-vec`). |
| Epoch/revision checks on edits and forgetting | **Keep.** They protect user trust and aren't expensive. |
| Topic overview (8 cards / 300 tokens) | **Keep.** It is useful for L2 routing. |

## 10. Revised build sequence: vibe first, harden second

| Phase | Goal | Contents | Exit |
| --- | --- | --- | --- |
| 0. Vibe prototype (2–3 days) | Test the core hypothesis | FastAPI + minimal web UI, streaming speaker, rich character sheet, `<pause>` protocol, multi-bubble output, session transcript in context, a hand-seeded "on my mind" board with vividness tags, time awareness | You talk to it for an evening and it *feels* right. Compare 2–3 speaker models blind and lock the prompt layout. |
| 1. Sleep + store | Durable gist memory | Migrations; notes, episodes, topics, people, canon, threads, relationship; L4 consolidation; L2 recall (FTS5 + vectors); short-term store with TTL | Restart keeps gist; callbacks work after a day. |
| 2. Human memory dynamics | Fading and feeling | Activation/decay, gist ladder, reconsolidation, mood, closeness, L5 wake, dated threads | Synthetic 1-day / 1-week / 1-month scenarios behave as in section 12. |
| 3. Memory UI and controls | Trust | List view → mind map; edit/pin/forget/disable; "why did you bring that up?" | Forget and edit are immediate and never resurrect. |
| 4. Hardening | Robustness | Most of the current Tasks 4, 5, 7, 8 test lists: cancellation, deletion races, budgets, SSE edge cases | Current Review Focus items pass. |
| 5. Optional | Delight | Life beats, double text, voice | Measured preference. |

The existing Task 1–12 test lists stay valuable. Most of them move into phases 1 and 4 rather than coming first.

## 11. Wellbeing and honesty guardrails

- **"Are you human?"** If asked sincerely, it answers honestly in the character's voice.
- **Crisis signals** go to the careful path, with gentle out-of-character support and resources.
- **No dependency nudges.** It is warm, but it never guilt-trips ("why didn't you come back?") and never encourages isolation.
- **Boundaries persist.** "Don't bring this up again" is stored as a boundary and never decays.

## 12. Evaluating "feels human"

- **Scenario suites** (synthetic):
  - callbacks after 1 day / 1 week / 1 month
  - **creepy over-recall** (precise recall of old trivia = fail)
  - **hedge correctness** (faded → fuzzy wording)
  - canon consistency across sessions
  - hesitation precision/recall on delicate vs casual turns
  - question rate and length mirroring
- **Human ratings:** blind A/B against the recent-context-only baseline the spec already proposes. Ask "felt like a friend" (1–7), plus "felt like a database" and "creepy" flags.
- **LLM-as-judge** for scale, with human spot checks.
- Keep the spec's latency and cost reporting as is.

## 13. Data model and prompt sketch

New or changed entities:

| Entity | Fields |
| --- | --- |
| memory_note (+) | detail, gist, gist_rung, strength, salience, recall_count, last_recalled_at, pinned; origin adds `character_said` |
| person | id, name, aliases, relation, timestamps; `episode_person` link |
| character_canon | id, kind (self_fact / opinion / promise / life_beat), content, created_at, revision |
| relationship_state | closeness, nicknames, running_jokes, support_style, boundaries, revision |
| character_state | mood_valence, energy, mood_note, updated_at |
| session | id, started_at, ended_at, consolidated; `session_message` with TTL (if short-term persistence is adopted) |
| note_vector | sqlite-vec virtual table keyed by note id |

The speaker prompt, ordered so the stable prefix can be cached by the provider (prompt caching cuts both latency and cost):

```
[stable, cached] character sheet · example exchanges · style rules · <pause>/bubble protocol · guardrails
[slow-changing]  canon highlights · relationship summary
[volatile]       now: Thu 21:40 · last chat 3 days ago · mood: a bit tired, upbeat
[volatile]       on your mind (use at most one, only if it fits):
                   (vivid) Razorpay interview Thursday; user was nervous; outcome unknown
                   (hazy)  sister Priya may have moved to Pune?
[volatile]       rhythm: two questions in a row, react this time
[recent]         session gist (if overflowed) + recent turns
[current]        user message
```

Model notes:

- **Speaker:** a small, fast model with streaming and prompt caching.
- **L4 consolidation:** can use a stronger model, since it runs about once per session.
- **Embeddings:** local.
- **Choosing:** pick the speaker by blind vibe comparison in Phase 0, not by benchmarks.

## 14. Decisions (2026-10-16)

1. **Short-term transcript.** It survives refresh and restart. Instead of a fixed 24 hours, its retention depends on how deep the conversation was: message count, how much the user wrote, delicate moments, and hesitations. The tiers are light ≈ 3 h, medium ≈ 24 h, and deep ≈ 72 h, capped by configuration. Once consolidation exists (Phase 1), the transcript is consolidated at conversation end, and the window only controls how long the verbatim version stays vivid.
2. **Hesitation.** It is triggered by the moment, not by schedule: delicate, awkward, emotional or tender situations, and problems that seem odd and have no immediate answer. How readily it happens depends on the personality (`pause_tendency` low/medium/high, plus a per-personality pause budget). Display has two modes behind one easy toggle: **tap to see** (default) and **hidden**.
3. **Character life beats.** Approved for a later phase (Phase 5).
4. **Memory search.** Both a local embedding model and a provider API sit behind one interface. We start with local.
5. **Personas.** Two or three common personalities ship first: Mira (warm), Jules (dry wit), and Sam (thoughtful, candid).
6. **Proactive double texts.** Later, off by default.
7. **Build order.** Vibe first, as in section 10.
