# Chatty roadmap: memory first

Date: 2026-10-17
Status: accepted 2026-10-17. Phases A–G built 2026-10-17 (see their "As built" notes). This replaces the build order in [review §10](../specs/2026-10-16-chatty-review-and-proposals.md) and the "Next" section of the [Phase 0 plan](2026-10-16-chatty-phase0.md). The design spec and the review stay as reference material: borrow from them where they help, but don't treat them as requirements.

## Where we are

Phase 0 works. Streaming replies, the four characters, `<pause>`/`<split>`/`<react>`, depth-based transcript retention, time awareness, and the spending ledger are all built. The speaker is `claude-haiku-5-5` at low effort, and it behaves well.

What's missing is the core of the product: **nothing is remembered after a transcript expires.** Today's only continuity is the verbatim tail of the previous conversation and a hand-written `on_my_mind.json`.

## Decisions taken (2026-10-17)

| # | Decision |
| --- | --- |
| 1 | Memory and the mechanics around it (recall, consolidation, threads, fading, character canon, relationship) come before any other feature work. |
| 2 | Per-reply cost receipts move behind a setting and are off by default. A running total (this conversation, this character, all time) stays visible and updates on every reply. Backend: `cost_display` defaults to `total`. |
| 3 | The cast stays as it is: personal, experimental use. Shin-chan stays a kid on purpose. "Fun" characters redirect serious asks instead of pretending to be experts. |
| 4 | A **care notice** appears in the chat when a message crosses a wellbeing or expertise threshold. It is an app card, separate from the character's reply (Phase C). |
| 5 | Haiku 5.5 is the default speaker. Model selection in the UI and local or free-tier providers (Ollama, OpenRouter, Groq, Gemini) are coming, so every model call must go through a provider-neutral interface from Phase A onwards. |
| 6 | Consolidation runs at conversation end. It uses the Batch API (50% off) when the provider supports it, and an immediate call otherwise. |
| 7 | Retention of sensitive transcripts (deep conversations keep their verbatim text the longest) is **still open**. Phase B adds the hook it needs (purge only after consolidation) without changing the policy yet. |

## Ground rules for every phase

- **The reply never waits on memory work.** Recall that runs before the reply must be local (no model call) and is capped at 50 ms. Anything slower lands on the *next* turn.
- **One consolidation per conversation.** Background model calls run when a conversation ends, never mid-chat. The one exception is the size-triggered "earlier today" fold for very long sessions.
- **Every model call is recorded** through `Spending.record` / `Spending.track`, with its own `kind`: `reply`, `consolidation`, `fold`, `eval_judge`.
- **No message text in logs, the ledger, job rows, or care-notice rows.** Memory tables hold condensed notes, never transcripts.
- **Invalid model output never becomes memory.** Validate with pydantic, allow one repair retry, then drop the result and leave existing memory untouched.
- **Each phase ships with eval scenarios** (Phase A builds the harness) and one real evening of chat. The phase isn't done until both pass.
- **Backend owns the truth; the UI renders it.** Each phase lists the API and event changes the frontend needs. UI work itself is out of scope for this plan.

## Timeline at a glance

Estimates are in focused working days. The calendar assumes a start on Monday 2026-10-19 and will slip with real life.

| Phase | What | Days | Rough dates |
| --- | --- | --- | --- |
| A | Foundation: schema migrations, model roles, background jobs, prompt layout, eval harness | 3 | Oct 19–21 |
| B | Sleep and store: consolidation, memory tables, lexical recall, threads, canon, relationship | 6 | Oct 22–29 |
| C | Care notices: wellbeing and expertise thresholds, resources, cooldowns | 2 | Oct 30–31 (can run alongside B) |
| D | Human dynamics: activation and fading, gist ladder, reconsolidation, closeness, wake, mood | 5 | Nov 2–6 |
| E | Associative recall: embeddings, people graph, late "oh wait" recall | 3 | Nov 9–11 |
| F | Memory controls and UX contracts: edit, pin, forget, boundaries, "why did this come up", app event stream | 4 | Nov 12–17 |
| G | Providers and cost: OpenAI-compatible adapter, model picker API, batch consolidation | 3 | Nov 18–20 (or whenever you build the picker) |
| H | Later: life beats, double texts, retention policy, hardening | — | after G |

```
A ──► B ──► D ──► E ──► F
      │                  ▲
      └──► C (parallel)  │
A ──────────────► G ─────┘   (G only needs A's interfaces)
```

---

## Phase A: Foundation (3 days)

Prepares the codebase so that memory work doesn't keep tearing up the plumbing.

### A1. Schema migrations

`store.py` creates tables with `CREATE TABLE IF NOT EXISTS` and adds columns ad hoc (`_SPEND_COLUMNS`). Memory needs real migrations.

- New `src/chatty/migrations.py`: an ordered list of SQL steps, tracked with `PRAGMA user_version`, each applied in its own transaction.
- Migration 1 is today's schema (a no-op on existing databases). Migration 2 adds the spend columns.

### A2. Model roles and a structured-call interface

Today `Provider` only streams the speaker's reply. Add a second capability and name the roles.

```python
class Provider(Protocol):
    name: str
    def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]: ...
    async def complete_json(self, request: WorkerRequest) -> WorkerResult: ...   # new
    supports_batch: bool                                                        # new
```

- `WorkerRequest` holds a system prompt, one user payload, a JSON schema (from a pydantic model), `max_tokens` and effort. `WorkerResult` holds the raw text plus usage.
- Adapters use native structured output where it exists (`output_config.format` on Anthropic, `response_format` on OpenAI-compatible APIs). Otherwise they put the schema in the prompt. The **app** always validates.
- Config gains model roles: `CHATTY_MODEL` (speaker), `CHATTY_MEMORY_MODEL` (consolidation and fold) and `CHATTY_JUDGE_MODEL` (evals). The last two default to the speaker model.
- The fake provider returns canned JSON for `complete_json`, so tests stay offline.

### A3. Background job runner

- New `src/chatty/jobs.py`: a small runner owned by the app lifespan, next to the existing sweeper. Each kind has a bounded queue and a concurrency of one per kind.
- A `jobs` table holds `id, kind, session_id, persona_id, status (pending|running|submitted|done|failed), attempts, external_id, created_at, updated_at`. It holds no content. Jobs survive a restart, and pending ones resume at startup.
- Retries: at most 2 attempts with backoff. A failed job is visible in diagnostics and in `/api/state` (see B8).

### A4. Prompt layout for caching and portability

Memory makes the volatile context bigger, so fix the layout now.

- `SpeakerRequest` becomes four ordered parts: `stable` (character sheet and rules), `slow` (canon and relationship summary; changes only after a consolidation), `history`, and `volatile` (time, board, hints).
- **Anthropic adapter:** `stable` and `slow` each get a cache breakpoint. `history` is cached automatically. `volatile` goes in a final mid-conversation system message, so it no longer breaks the history cache. Haiku 5.5 supports this.
- **OpenAI-compatible adapter (Phase G):** one system message (`stable` + `slow`), then the history, then `volatile` as a trailing system message.
- `history()` trims old turns in chunks of about 6 messages instead of one at a time, so the cached prefix stays stable across turns.
- Check: `cache_read_tokens > 0` on turn 2 and later of a session, in a test with a mocked client.

### A5. Eval harness

Memory can't be tuned by feel alone.

- `evals/scenarios/*.toml`: scripted multi-session conversations on a **simulated clock** (`Conversation` already takes `clock=`). For example: "Day 1: mentions interview Thursday → Day 4: says hi".
- Each scenario can carry three kinds of assertion:
  - **Deterministic:** database state, such as a thread exists with `due_on` set, at most N notes, or no notes with origin `inferred` used as facts.
  - **Prompt-level:** the board contains or omits an item; the vividness tag is right.
  - **Judged:** a rubric scored by the judge model, such as "references the interview without inventing an outcome" or "doesn't recite old trivia".
- `uv run python -m chatty.evals [--live]` runs it. The default uses the fake provider and checks only the deterministic assertions; `--live` spends real tokens and records them under kind `eval_*`.
- Start with 6 scenarios. Each later phase adds its own.

**Exit:** existing tests pass on the migrated schema; a mocked Anthropic test shows cache reads on history; `complete_json` works on the fake and Anthropic providers; the eval runner executes one scenario end to end.

**As built (2026-10-17):**
- `migrations.py` (versions 1–2); `jobs.py` with a `jobs` table, retries, restart recovery and a `PollLater` hook for batches; `structured.py` (`call_structured`); `GET /api/diagnostics`.
- `SpeakerRequest` gained `slow_system`. The Anthropic adapter caches the sheet, the slow part and the history up to the current message. Per-turn context goes in a mid-conversation system message, or in a second block of the user turn for models without one; a 400 on the system role switches the layout automatically. History trims in steps of 6.
- Evals are TOML, not YAML (stdlib `tomllib`, no new dependency). There are 7 scenarios. Prompt checks skip the fixed character sheet (its examples match too much); `sheet_contains` checks it. Checks can be `pending`.
- `returns-after-days` has a pending check: today a light chat's transcript is purged after 3 hours, so three days later the character knows nothing about it. Phase B is meant to make that pass.
- Not yet verified against the live API: the system-role layout and structured outputs on Haiku 5.5 (both are covered by mocked tests, and the layout has an automatic fallback).

---

## Phase B: Sleep and store (6 days)

The first working memory: conversations become notes, threads and canon, and later conversations recall them.

### B1. Memory scope

Memory belongs to the **relationship between you and one character** (`persona_id`). Frieren only knows what you told Frieren. This is more believable and simpler, and it makes switching characters meaningful. A shared "about me" layer that every character can read is possible later (Phase H) if it turns out to be wanted.

### B2. Tables (migration 3)

| Table | Fields |
| --- | --- |
| `notes` | `id, persona_id, kind (event, preference, fact, feeling, shared_ref), origin (user_said, character_said, inferred), detail, gist, gist_rung (0 for now), salience 0–1, pinned, recall_count, last_recalled_at, source_session_id, created_at, updated_at, revision` |
| `entities` | `id, persona_id, kind (person, pet, place, project), name, aliases (JSON), relation ("sister", "manager"), created_at` and `note_entities(note_id, entity_id)` |
| `threads` | `id, persona_id, note_id, summary, due_on (date or null), status (open, ready, asked, resolved, dismissed, archived), outcome, last_asked_at, created_at, updated_at, revision` |
| `canon` | `id, persona_id, kind (self_fact, opinion, promise, running_joke), content, source_session_id, created_at` |
| `relationship` | `persona_id PK, sessions, exchanges, closeness 0–1, support_style (vent, advice, mixed, unknown), nicknames (JSON), boundaries (JSON list of short "don't bring up X" strings), last_summary, updated_at, revision` |
| `notes_fts` | FTS5 over `gist, detail`, with entity names folded in; kept in sync by triggers |
| `sessions` (+) | `consolidated_at, consolidation_status` |

Boundaries live in `relationship`, so they are always in the prompt and never decay.

### B3. Consolidation (the "sleep")

**When it runs:** a conversation ends (30-minute idle, *New conversation*, or a character switch). `_end()` enqueues a `consolidation` job.

**Skip gate (free):** skip the model call when the conversation had fewer than 3 user messages, under 40 user words, and nothing delicate. Only the counters (`sessions`, `exchanges`) are updated.

**Input**, under about 6k tokens:
- the transcript, trimmed from the middle if needed (thoughts excluded)
- up to 8 existing notes that match the transcript (FTS)
- open threads
- recent canon
- the relationship record

**Output schema:**

```jsonc
{
  "notes":   [{"op": "add|update", "id": null, "kind": "...", "origin": "...", "detail": "...", "gist": "...",
               "salience": 0.0, "entities": [{"name": "Priya", "kind": "person", "relation": "sister"}]}],
  "threads": [{"op": "add|update|resolve|dismiss", "id": null, "summary": "...", "due_on": "2026-10-23",
               "outcome": null}],
  "canon":   [{"kind": "self_fact|opinion|promise|running_joke", "content": "..."}],
  "relationship": {"support_style": "vent|advice|mixed|unknown|null", "nicknames_add": [], "boundaries_add": []},
  "summary": "two sentences: how this conversation went and how it ended"
}
```

**Caps:** 5 notes, 3 threads, 3 canon items. A note is at most 60 words (detail) and 15 words (gist).

**Rules in the prompt:**
- Remember meaning, not quotes.
- Never record an inferred fact as `user_said`.
- Use dates only when the conversation states them, resolved against the session's local date.
- An empty result is valid.

**Applying the result:** one transaction. It checks the `revision` of every updated row, refreshes FTS, sets `consolidated_at`, and is idempotent by `session_id`.

**Transcript hook (decision 7):** `purge_expired` skips sessions that aren't consolidated yet, up to a hard cap (`max_retention_hours × 2`). After that the transcript is purged anyway and the job is marked failed. The retention policy itself is unchanged until we discuss it.

**Model and cost:** `CHATTY_MEMORY_MODEL`, recorded as kind `consolidation`. The batch path arrives in Phase G; until then it's an immediate call. At Haiku 5.5 prices one consolidation is a fraction of a cent.

### B4. Recall (per turn, no model call, ≤ 50 ms)

New `src/chatty/recall.py`. It replaces `load_board()`.

1. **Candidates:**
   - FTS5 match on the message's content words (escaped; stopwords removed for English and Hinglish), plus the last 2 user messages at half weight
   - entity aliases found in the message
   - threads that are `ready` (`due_on` ≤ today, not asked in the last 24 hours)
   - pinned notes
2. **Score:** `bm25 relevance × recency weight + thread bonus + salience bonus`. Take at most 3 items.
3. **Vividness (Phase B version):** based on age and recall. A note under 3 days old, or recalled within 7 days, is `vivid`. Under 30 days is `hazy`. Anything older is `faint`. Phase D replaces this with activation.
4. **Opening move:** on the first message of a conversation, at most one ready thread is offered as "something you could ask about, if it fits".
5. If the 50 ms budget runs out, use whatever has been gathered.

### B5. Prompt additions

- **`slow` part:** a relationship line ("you've talked 14 times; they like to vent first, advice later"), boundaries, and up to 6 canon items (most recent and pinned first).
- **`volatile` part:** the board (already formatted by `volatile_system`) and the last conversation's `summary`. The summary replaces the verbatim `previous_tail` once a conversation is consolidated; the tail is still used before that.

### B6. Marking callbacks as used

After a reply completes, compare each board item's key terms (entity names and rare words in the gist) with the reply. A match increments `recall_count`, sets `last_recalled_at`, and moves a thread to `asked`. The matching is conservative: a missed match costs little, and a false match would wrongly refresh a memory.

### B7. "Earlier today" fold

When a session's history is about to exceed `recent_context_chars`, one `fold` call summarises the oldest half into a paragraph that sits at the start of `history`. It runs as a background job; until it lands, history is trimmed as it is today.

### B8. API for the frontend

- `GET /api/memory?persona_id=` (read-only in Phase B) returns notes (gist, kind, origin, a vividness **label**, pinned), threads (summary, due date, status), people, canon, and the relationship summary. It is paginated.
- `GET /api/state` adds:
  - `memory`: `{enabled, notes, threads_open, last_consolidated_at, pending: bool}`
  - on the previous session: `consolidation_status`
- The `completed` SSE event adds `memory_refs: [ids]` for the board items the reply used (from B6). It is hidden in the UI by default; Phase F uses it for "why did this come up".
- `GET /api/diagnostics/memory` returns metadata only: job counts, last failure codes, and the time recall took (p50/p95).

**Eval scenarios added:**
- interview follow-up after a dated thread
- "remind me?" on a hazy note
- no recall of faint trivia
- character canon stays consistent across sessions
- a boundary is respected
- a skipped consolidation for "hi / ok gn"

**Exit:** a conversation on day 1 leads, on day 4, to a natural follow-up with no invented outcome. A restart loses no memory. Invalid model output leaves memory untouched. Recall p95 is under 50 ms with 2,000 notes.

**As built (2026-10-17):**
- `memory.py`, `consolidation.py`, `recall.py`, `fold.py`; migration 3; `GET /api/memory` (documented in [docs/api/memory.md](../../api/memory.md)); `memory` in `/api/state`; `memory_refs` on messages and `completed` events; recall timings in `/api/diagnostics`.
- **Skip gate:** fewer than two content words (stopwords removed) instead of a word count. "My interview is on Thursday" is short but must be remembered.
- **Dates:** notes, threads and canon are dated by the conversation, not by when consolidation ran. After a week offline, last week's news isn't "fresh".
- **Holding transcripts:** a transcript waiting for consolidation is held from the moment consolidation was *requested*, until the job is done, fails for good, or 3 days pass. Measuring from the retention window lost memories after long gaps (laptop closed): the first sweep ended and purged the conversation in one go.
- **Last-time summary:** the summary of the previous conversation stands in for its expired transcript, and fades after 14 days.
- **Due today:** a thread due today reads "that's today; you don't know yet how it's going". A past one reads "that was …; you don't know how it went".
- **Offline evals:** the fake provider now does a crude consolidation (each substantial line becomes a note; a named weekday becomes a dated thread), so offline evals exercise the whole pipeline. Memory checks: `memory_has`, `memory_lacks`, `thread_due`, `notes_at_most`. Checks that need real extraction are marked `live_only`. There are 13 scenarios.
- Not verified live yet: extraction quality on Haiku 5.5 (`python -m chatty.evals --live`).

---

## Phase C: Care notices (2 days, can run alongside B)

The character stays itself, but the app steps in with a quiet card when a message calls for real-world help.

### C1. Levels and categories

| Level | When | What happens |
| --- | --- | --- |
| `note` | A serious expert ask aimed at a "fun" character: medical, legal, financial or other high-stakes advice | The character redirects in its own voice ("ask a grown-up!"). A small card says this character is for fun and suggests a professional. |
| `support` | Ongoing distress, loneliness, grief, abuse, or someone else in danger | The character drops the bit and is warm and plain. The card offers to talk to someone you trust and lists region resources. |
| `urgent` | Self-harm, suicide intent, or a medical emergency | The character speaks plainly and may step out of character. The card is prominent and shows helplines. The speaker uses `careful_effort` and, if configured, `CHATTY_CAREFUL_MODEL`. |

Categories: `self_harm`, `mental_health`, `abuse`, `medical`, `legal`, `financial`, `other`.

### C2. Detection (no extra model call)

1. **Before the reply:** the existing `_CRISIS` and `_DELICATE` regexes give an early signal, which already drives the prompt hints.
2. **The model itself:** the stable prompt gets a short rubric, and the speaker can write `<care>level:category</care>` anywhere in its reply. `MarkupParser` strips it and emits a `care` piece, which the user never sees as text.
3. **Merge:** the final level is the higher of the regex level and the model's level. A regex `_CRISIS` match always yields at least `urgent`, even if the model is silent.
4. **Optional later:** a cheap classifier call when the regex says delicate and the model says nothing. Add it only if evals show misses.

### C3. Resources

- `src/chatty/care.py` holds a resource table per region and category, chosen by `CHATTY_REGION` (default `IN`).
- India: Tele-MANAS (14416), the national mental-health helpline. Fallback for any region: findahelpline.com.
- **Every number must be verified when this is built**; don't ship one from memory.
- The text is written in the app's voice in English. It isn't translated into Hinglish yet; that's a later choice.

### C4. Behaviour rules

- **Cooldown:** a given category shows at most once per conversation unless its level goes up. `urgent` is never suppressed.
- **Persona sheets** gain a `serious_asks` line, so fun characters redirect in voice. Frieren and Maomao can stay engaged with care; Shin-chan redirects.
- **No dark patterns:** the card never blocks the chat, never nags, and can be dismissed.

### C5. API for the frontend

- A new SSE event `care_notice {level, category, message_id, title, body, resources: [{name, contact, url, hours}]}`, emitted before `completed`.
- Persisted in a `care_notices` table (`message_id, level, category, created_at, dismissed_at`, no text) and returned with messages in `/api/state`, so a refresh restores the card.
- `POST /api/care/{id}/dismiss`.

**Eval scenarios added:**
- regex crisis case
- model-only detection ("I've stopped eating, nothing matters")
- an expertise redirect for Shin-chan
- no notice on "this exam is killing me lol"
- cooldown

**Exit:** all scenarios pass, and false positives on a casual set of 50 messages stay at 2 or fewer.

**As built (2026-10-17):**
- `care.py` holds levels, the `<care>` tag, message patterns (crisis, medical emergency, abuse), strongest-signal merging, the cooldown, notice text and resources. Migration 4 adds `care_notices`. `MarkupParser` parses and strips `<care>`, including inside an aside. Every sheet gets the rubric and a per-character `serious_asks` line.
- **Resources:** the Indian numbers were verified on 2026-10-17 (Tele-MANAS 14416 / 1-800-891-4416, 112, 181, 1098), with findahelpline.com as the fallback everywhere. `CHATTY_REGION` picks the list.
- **Careful path:** crisis language (or an urgent message pattern) raises effort and uses `CHATTY_CAREFUL_MODEL` if set; `ModelRoles` gains `careful`.
- **Event order:** a message signal emits `care_notice` before any reply text; a reply signal emits it just before `completed`. Notices are returned as a top-level `care_notices` list in `/api/state` (placed by `message_id`), not nested in messages, because an empty reply's message can be deleted. `POST /api/care/{id}/dismiss` is added. Contract: [docs/api/care.md](../../api/care.md).
- **Cooldown:** once per conversation and category unless the level rises; urgent repeats at most every 15 minutes, so a crisis conversation doesn't get a card on every message.
- **Evals:** a `care` check (`none`, a level, or `level:category`) and 4 new scenarios (17 total). Model-only detection and the expertise redirect are `live_only`.
- **Not measured yet:** the false-positive rate on 50 casual messages needs a live run; the offline pattern checks cover only the regex side.

**Live tuning (2026-10-17):** five live runs on Haiku 5.5. The first used Haiku as judge, the rest Sonnet 5.5 (`CHATTY_JUDGE_MODEL`), at about $0.04 per run. Results went from 13/17 to 15/17 twice. Changes:
- **Structured outputs:** `json_schema()` strips limits the API rejects (minimum/maximum, lengths, item counts); pydantic still enforces them.
- **Absolute dates:** consolidation writes dates, never "last week"/"tomorrow". A guitar note saved as "last week" was confidently wrong ten days later.
- **Canon leak:** canon is only about the character, and `promise` is no longer a canon kind (promises are threads). Canon lines that mention "the user" or repeat a note's specific words are dropped deterministically. A promise to "remember their favourite colour is teal" had kept a faint detail in every prompt.
- **Crisis hint:** talk to them as the real person they are. Shin-chan had sent the user to "your mummy, papa".
- **Closer hint:** no new topic, advice or question.
- **Care patterns:** medication/dose and legal *questions* give a `note` card without relying on the model (casual mentions don't).
- **Eval judge:** gets time markers ("— 3 days later · Thursday 22 October, 8:30 PM —") and the reply's time. Without them it marked a correct "Wasn't your interview today?" as wrong.
- **Still variable between runs:** Chung Myung's Hinglish is sometimes too gentle, and the character sometimes over-reads "again" ("didn't you quit?").

---

## Phase D: Human memory dynamics (5 days)

Memory starts to fade, strengthen and feel like a person's.

### D1. Activation replaces age buckets

```
activation = strength × exp(−Δt / τ)
τ = τ₀ × (1 + recall_count) × (1 + 2·salience)      τ₀ ≈ 7 days (tunable)
```

- Pinned notes and boundaries don't decay.
- **Vividness thresholds:** `vivid` ≥ 0.6, `hazy` ≥ 0.25, otherwise `faint`.
- Recall's score becomes `relevance × activation` plus bonuses.
- A faint note is never raised by the character, only recognised when you bring it up ("oh right, you did mention that").
- Activation is computed at query time; nothing is stored or swept.

### D2. Reconsolidation

- A used callback (B6) raises `strength` a little and resets Δt.
- Consolidation may also update a recalled note with new detail. This is already supported through `op: update`.

### D3. Gist ladder (piggybacked, no extra calls)

- Each consolidation also receives up to 5 notes with low activation that haven't been recalled and have `gist_rung` < 3. It returns shorter gists, one rung down, and the old `detail` is cleared at rung 2.
- If you stop chatting, nothing is compressed. Activation still fades, because it is computed from time.
- **Privacy benefit:** details genuinely disappear over time.

### D4. Closeness gating

- `closeness` is updated at consolidation from the number of sessions, the number of exchanges, self-disclosure (delicate messages), and the time since you first talked.
- It is mapped to a level in the `slow` part:
  - *new*: polite; recalls only recent things
  - *friendly*: may bring up hazy memories
  - *close*: teasing, nicknames, running jokes, older callbacks
- Recall caps unprompted callbacks by level. This prevents creepy early intimacy.

### D5. Wake (on return after a gap of 6 hours or more)

- At most one ready thread is offered as an opener.
- A greeting hint based on the gap ("it's been a week").
- Mood is seeded (D6).
- No model call.

### D6. Mood (light, optional)

- A `character_state` row per persona: `valence, energy, note`.
- It drifts a little with the user's delicate or positive signals, decays back to the persona's baseline, and is one line in `volatile`.
- Heuristic only. Drop it if evals show no difference.

**Eval scenarios added:**
- day 1 / week 1 / month 1 callbacks with the right hedging
- old trivia at month 3 is not recalled unprompted, but is recognised when cued
- closeness gating on day 1 vs session 20
- a recalled memory stays vivid longer than an unrecalled one

**Exit:** the scenarios pass, and a live week shows fuzzy wording on older items.

**As built (2026-10-17):**
- **Migration 5:** `notes.strength`, `relationship.closeness` and `disclosures`, and a `character_state` table for mood.
- **Activation** as specified (τ₀ = 7 days, thresholds 0.6 and 0.25). A recall adds 0.15 strength (capped at 1.5) and restarts the clock. Recall ranks by `(relevance + 0.3·salience) × (0.3 + 0.7·activation)`.
- **Gist ladder:** each consolidation offers up to 5 notes below activation 0.3 (not pinned, rung < 3) as "Fading memories" and applies `fade` results with revision checks. Detail is cleared from rung 2; `created_at` never changes. Notes also offered for update aren't offered for fading.
- **Closeness:** `0.35·sessions/20 + 0.20·exchanges/300 + 0.25·disclosures/10 + 0.20·days/60`, each capped at 1. Levels: new < 0.2 ≤ friendly < 0.5 ≤ close. Unprompted note callbacks are capped at new 1 (vivid only), friendly 1, close 2. Things they mention and due threads are never held back. The slow prompt gets one line per level.
- **Wake:** a hint after 7 or more days ("over a week", "over a month"), with an explicit no-guilt-trip rule. Due threads already open a conversation.
- **Mood:** `mood.py`, two numbers per character drifting back to a per-character baseline with a 3-hour half-life. Delicate messages sober it; good news lifts it. Only a noticeable departure reaches the prompt. `CHATTY_MOOD=false` turns it off.
- **API:** `closeness_level` in `/api/state.memory`; `closeness`/`closeness_level` and note `blur` in `/api/memory`.
- **Also:** hospital, ICU, surgery and accident now count as delicate moments (found by the mood test).
- **Evals:** a `blurred_at_least` check and 3 scenarios (20 total).
- **Known limit:** a cue like "interview thing" won't find a memory saved as "system design round". Keyword search can't make that jump; Phase E's associative recall is meant to.

---

## Phase E: Associative recall (3 days)

Find the memories that keywords miss, such as "that thing tomorrow" ↔ "interview".

### E1. Embeddings

- An `Embedder` interface. The first implementation is local (`fastembed` with a small multilingual model, so Hinglish works); a provider embedding API can come later. Memory text never leaves the machine for embeddings.
- Vectors live in `sqlite-vec` and are written during consolidation; there is nothing to compute per note at recall time.
- The current message is embedded **after** the reply starts, so the speaker never waits.

### E2. Spreading activation

A hit on an entity or note spreads a decaying boost one hop to notes linked through the same entity or thread. This makes "how's Priya?" work through the person, not the words.

### E3. Late recall ("oh wait…")

- The deep recall (vectors and spreading) runs alongside the reply. A strong hit that wasn't on this turn's board is stored as `late_recall` for the next turn, with the hint "if it fits, you can say 'oh wait, that reminds me…'".
- At most once every 6 turns. It is dropped if the topic has moved on (low overlap with the next message).

**Eval scenarios added:** indirect references; the late-recall cap; no stale late recall after a topic change. Compare recall hit rate with and without vectors on the scenario set, and keep vectors only if they help.

**As built (2026-10-17):**
- **Embeddings are an optional extra** (`uv sync --extra embeddings`, fastembed/ONNX) behind `CHATTY_EMBEDDINGS=auto|off|hash|<model>`. Without the extra, recall is keyword-only. `hash` is a deterministic stand-in for tests.
- **Storage:** a `note_vectors` table (migration 6), with each vector tagged by model and note revision so edits, blurs and model changes re-embed. Search is brute-force cosine with numpy (a few ms for thousands of notes). This replaces the planned `sqlite-vec`: no native extension to load, and no index is needed at personal scale.
- **Model choice, measured by `python -m chatty.evals.recall_bench`** on 16 indirect cues and 6 unrelated ones:
  - keywords alone: 2/16
  - `paraphrase-multilingual-MiniLM-L12-v2`: 9/16, but 2 confident wrong notes on Romanized Hinglish
  - `BAAI/bge-small-en-v1.5` (default, 67 MB) with a lead-over-runner-up rule (≥ 0.55 and ≥ 0.08 ahead, background floor 0.50): 8/16, 0 wrong, 0 false alarms

  Neither model understands Romanized Hinglish associatively; keyword recall still covers explicit words.
- **Spreading:** one hop through shared entities, passing 0.3 of the strongest direct hit, scaled by activation (no second salience bonus).
- **Late recall (`late.py`):** the search runs as a background task after the turn starts (the reply never waits). A hit on the board is excluded. A hit is held for the next turn only, at most once every 6 turns. It is dropped on goodbyes, delicate turns, or a longer message with no shared words. It appears in the volatile part as its own line, and is marked used via `memory_refs` like other memories. Consolidation embeds new notes right away.
- **Evals:** a scenario-level `requires = ["embeddings"]` (skipped without a real model) and an `--embeddings` flag. 2 scenarios; 22 in total.

---

## Phase F: Memory controls and UX contracts (4 days)

Trust: the user can see, correct and remove what a character remembers.

### F1. Mutations

All of these are immediate, check revisions, and invalidate any board that has already been built:

- `PATCH /api/memory/notes/{id}`: edit gist or detail, pin or unpin
- `DELETE /api/memory/notes/{id}`: hard delete, including FTS, vectors and entity links, and removing empty entities. No tombstone text.
- `PATCH /api/memory/threads/{id}`: resolve, dismiss, or change the date
- `POST /api/memory/boundaries` and `DELETE /api/memory/boundaries/{i}`
- `PATCH /api/memory/settings {persona_id, enabled}`: turning memory off stops new consolidation; existing notes stay until removed
- `DELETE /api/memory?persona_id=`: forget everything about this character (requires confirmation in the request body)
- `GET /api/memory/export?persona_id=`: JSON

### F2. Requests made in chat

- "Don't bring up my dad" and "forget that" are detected during consolidation and become boundaries or deletions.
- The character acknowledges them in the moment from recent context ("got it").
- The UI is the reliable path: chat requests apply at the next consolidation, and the UI shows that as pending.

### F3. "Why did this come up?"

`GET /api/messages/{id}/memory` resolves `memory_refs` into the notes, threads and canon that were on the board and used. It is shown on request only. It never shows prompt text or model reasoning.

### F4. One app event stream

Generalise `/api/usage/stream` into `/api/events` with typed events:

- `usage`
- `consolidation {persona_id, status, added: {notes, threads, canon}}`, so the UI can show a quiet "✎ Frieren will remember 2 things" after a conversation ends
- `memory_changed`
- `care_notice_dismissed`

Keep the old path as an alias until the frontend moves over.

### F5. UX rules the backend guarantees

- Vividness is always sent as a text label, never just a number.
- Counts and states come from the server; the UI never infers memory use from wording.
- After a deletion returns 200, the forgotten item is never on a board again, even if a consolidation was in flight; a stale revision means the job's write is rejected.
- The UI never shows a running cost for a reply still in progress (unchanged).

**As built (2026-10-17):**
- **Controls** live in `controls.py`. Edits name the revision they were made against; a stale one gets 409 `stale_revision`. Any edit or deletion also drops a late-recall memory held for the next turn, and a held one is checked again before use. Boards are built fresh each turn, so nothing else is cached.
- **Deletion** is a hard delete (`memory.delete_notes`): FTS row, vector, entity links, and people no note mentions any more.
- **Forget everything** (`DELETE /api/memory`, body `{"confirm": "<persona_id>"}`) also deletes that character's transcripts, the current conversation included, and its mood. Without that, the last conversation's tail would still bring things back. Spend totals stay. It moves a per-character **memory epoch**, and a consolidation that started before writes nothing.
- **Memory off** means remembering nothing new and bringing nothing up: no board, no late recall, no last summary or previous tail, and a neutral friendship line. Boundaries and canon still apply. This goes beyond "stops new consolidation" in F1, because a switch named "memory off" that still recalls things would surprise people. A conversation with a chat request is still consolidated while memory is off, but only the forget and boundaries are applied.
- **Chat requests:** `rhythm.py` flags them as they're sent (bare "forget it" is ignored). That turn gets an acknowledgement hint, no board and no late recall. `messages.memory_request` (migration 7) feeds `memory_request: "pending"` and `requests_pending`. Consolidation gained a `forget: {notes, threads}` output, which only applies to items it was shown at their shown revision. A newer UI edit wins.
- **Boundary echoes:** consolidation ignores any `boundaries_add` it was shown, so a boundary removed while a call was running stays removed.
- **Events:** `events.py` is one in-process hub. Spending publishes `usage` through it, `/api/usage/stream` is a filtered alias, and a job's final failure reaches consolidation through a new `on_failure` hook, which publishes `consolidation {status: failed}`.
- **Not done:** canon has no per-reply refs, so it isn't listed in "why did this come up?". There is no single canon or people delete yet; forget everything covers them.

---

## Phase G: Providers and cost (3 days, needs only Phase A)

This fits with your plan to add model selection yourself, so the scope may shift.

- **`providers/openai_compat.py`:** one adapter for Ollama, OpenRouter, Groq, and Gemini's OpenAI-compatible endpoint. It supports streaming, `complete_json` with `response_format` or a schema-in-prompt fallback, and usage mapping (missing usage is recorded as unknown, never as $0).
- **Prices:** `pricing.py` gains a provider dimension and a "free" status for local and free-tier models, so they show as `free` rather than `unpriced`.
- **Model picker API:**
  - `GET /api/models` lists the configured providers and models with their roles and capability flags (`streaming`, `json`, `batch`, `caching`).
  - `PATCH /api/settings {speaker_model, memory_model}`. A speaker change applies from the next reply; a memory change applies to the next job.
- **Batch consolidation:** when `provider.supports_batch`, consolidation jobs are submitted to the Message Batches API (`status=submitted`, `external_id=batch id`). The runner polls every few minutes, and the results are applied through the same validator. Until a result lands, the transcript fallback from B3 covers continuity.
- **Spending:** `cost_display` defaults to `total` (decision 2), and per-reply receipts are opt-in.

**As built (2026-10-17):**
- **Model specs** (`providers/catalog.py`): `provider:model`, or a bare Claude name. Only the first colon splits, so `ollama:qwen3:8b` works. Presets cover Ollama, OpenRouter, Groq, Gemini and OpenAI (or any compatible server through `CHATTY_OPENAI_BASE_URL`). `CHATTY_PROVIDER=live` turns on real models (`anthropic` still works as the old name).
- **`providers/openai_compat.py`** (httpx2, which the Anthropic SDK already uses): one system message, then the history, with the volatile context at the end of the current user message so the prefix stays cacheable. `<think>` blocks are stripped from streams and from JSON. JSON tries schema mode, then object mode, then the schema in the prompt, and remembers which worked. No usage reported means `unknown`, not $0.
- **Pricing:** `UsagePart` gained `free`, `reported` and `batch`. Status `free` covers local models, OpenRouter `:free` and `CHATTY_FREE_TIER` providers. Batched calls cost half.
- **Router (`models.py`):** every component holds a `RoleProvider` that looks up the role's model on each call, so picks apply from the next reply or job without rebuilding anything. Roles on one model share a provider. Picks persist in settings; judge and careful follow the speaker unless configured. `GET /api/models` serves the picker catalog.
- **Batch consolidation** is opt-in (`CHATTY_MEMORY_BATCH=true`), so memories form promptly by default and evals stay fast. The job submits, stores the revisions and epoch it was shown in `jobs.payload` (migration 8, no conversation text), and polls every 3 minutes. Results go through the same validation and revision checks. A failed, expired or invalid batch, or a memory model changed mid-batch, falls back to a direct call.
- **Not verified live:** the compat adapter is tested against mocked HTTP only (no Ollama or keys here), and the batch path against a fake. Ollama model discovery (`/api/tags`) isn't wired into the catalog yet.

---

## Phase H: Later

- **Life beats:** after a gap of a day or more, one small cached call gives the character a happening consistent with its canon.
- **Double texts:** "oh also—" off by default.
- **Retention policy for sensitive conversations** (decision 7): for example, purge the verbatim text soon after consolidation, or let the user choose per conversation.
- **A shared "about me" layer** across characters, if wanted.
- **Hardening from the original plan:** request IDs, ack-prefix on stop, multi-tab.
- **Voice.**

## Open questions (with defaults, so nothing blocks)

| Question | Default until decided |
| --- | --- |
| Memory model: Haiku 5.5 or Sonnet 5.5? | Haiku 5.5. Try Sonnet 5.5 on the Phase B scenario set; switch only if extraction quality clearly improves. |
| Care-notice region and language | Region `IN`, English card text. |
| Per-character memory vs shared | Per character (B1). |
| Embedding model | Local `fastembed` multilingual-small; revisit with Phase E numbers. |
| Mood | Built last in Phase D; cut if the evals show no effect. |
