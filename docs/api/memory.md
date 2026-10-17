# Memory API

What each character remembers about the person, how the frontend can show it, and how the person can correct or remove it ([roadmap](../superpowers/plans/2026-10-17-chatty-memory-roadmap.md), phases B–F).

## How memory forms

- A conversation ends after 30 quiet minutes, on *New conversation*, or on a character switch. It is then **consolidated** in the background: one model call (kind `consolidation` in the [usage API](usage.md)) turns the transcript into a few condensed notes, dated threads, things the character said about itself (canon), and relationship details.
- Small talk ("hi", "ok gn") is counted without a model call.
- Memory belongs to one character. Frieren only knows what you told Frieren.
- Memories are condensed meaning, never transcripts.
- **Vividness** comes from a forgetting curve. An ordinary memory stays vivid for about 6 days and hazy for about 15; one that mattered lasts about twice as long, and each time it comes up in a reply it is strengthened and its clock restarts. Pinned memories don't fade. Faint memories are never raised by the character, only recognized when the person brings them up.
- **Blur:** when a conversation is consolidated, up to five faded memories are rewritten one step vaguer (exact names and numbers go first, then specifics). From the second step the detail is gone for good. Blurring never changes when a memory happened.
- **Closeness** (`new`, `friendly`, `close`) grows with conversations, what they've shared, and time. It limits how many older memories the character brings up unprompted, and how familiar it acts.
- **Recall by meaning** (optional `embeddings` extra): while a reply streams, a local embedding search looks for a memory related in meaning to what they said. A clear match that wasn't already in play can surface on the next turn as "oh wait, that reminds me…". That happens at most once every six turns, never on a goodbye or a delicate moment, and not if the subject has changed. A memory it brings up appears in that reply's `memory_refs` like any other.
- A transcript waiting to be consolidated is kept past its normal window until the job finishes (or fails for good, or 3 days pass).

## `GET /api/state` → `memory`

```jsonc
"memory": {
  "enabled": true,                 // memory on for the current character (see settings below)
  "notes": 4,                      // for the current character
  "threads_open": 1,
  "last_consolidated_at": "2026-10-19T20:41:00+00:00",   // or null
  "pending": false,                // a finished conversation is still being remembered
  "requests_pending": 0,           // "forget that" / "don't bring up X" said in chat, not yet applied
  "closeness_level": "new"         // new | friendly | close
}
```

Messages in `/api/state` carry:

- `memory_refs`: the memories that reply drew on, as ids such as `"note:12"` or `"thread:3"`. The same list arrives on the `completed` stream event. It is empty for most replies. Resolve it with [`GET /api/messages/{id}/memory`](#get-apimessagesidmemory) when the person asks; it is hidden by default.
- `memory_request`: `"pending"` on a user message that asked to forget something or drop a subject, otherwise `null`. The `accepted` stream event carries `memory_request: true|false` for the message just sent.

## `GET /api/memory`

Query: `persona_id` (default: the current character; unknown ids return 422), `limit` (1–200, default 50), `before_id` (cursor from `next_before_id`).

```jsonc
{
  "persona_id": "frieren",
  "enabled": true, "notes": 4, "threads_open": 1,
  "last_consolidated_at": "…", "pending": false,
  "relationship": {
    "sessions": 6, "exchanges": 41,
    "first_met_at": "2026-10-16T18:02:00+00:00",
    "support_style": "vent",          // vent | advice | mixed | unknown
    "nicknames": [], "boundaries": ["don't bring up my ex"],
    "last_summary": "They told me about the interview and went to bed nervous.",
    "last_summary_at": "…",
    "closeness": 0.31, "closeness_level": "friendly",
    "revision": 7                     // for removing a boundary safely
  },
  "notes": [{
    "id": 12, "kind": "event",        // event | preference | fact | feeling | shared_ref
    "origin": "user_said",            // user_said | character_said | inferred
    "gist": "Has a backend interview at Razorpay on Thursday",
    "detail": "Nervous about the system design round.",
    "vividness": "vivid",             // vivid | hazy | faint
    "vividness_label": "Remembers clearly",
    "pinned": false, "blur": 0,     // 0 as remembered; 1-3 as details have faded
    "people": ["Priya"],
    "recall_count": 1, "last_recalled_at": "…", "created_at": "…",
    "revision": 2                     // send it back when editing
  }],
  "next_before_id": null,
  "threads": [{
    "id": 3, "summary": "Razorpay interview", "due_on": "2026-10-22",
    "status": "open",                 // open | asked | resolved
    "ready": true,                    // due and not asked about in the last day
    "outcome": null, "last_asked_at": null,
    "revision": 1
  }],
  "people": [{ "id": 1, "kind": "person", "name": "Priya", "relation": "sister" }],
  "canon": [{ "id": 2, "kind": "opinion", "content": "Thinks design rounds are theatre", "created_at": "…" }]
}
```

Notes are newest first. Show vividness with its label (text), not only as opacity or color.

## Changing memory

Every change applies immediately and returns the updated item. Errors use the usual `{code, message, retryable}` body. An edit must send the `revision` it was made against; if the item changed since (an edit in another tab, or a conversation being remembered), the answer is **409 `stale_revision`**: reload and try again. Unknown ids are 404; bad values are 422 `bad_memory`.

### `PATCH /api/memory/notes/{id}`

```jsonc
{ "revision": 2, "gist": "…", "detail": "…", "pinned": true }   // any of gist, detail, pinned
```

`gist` is 1–160 characters, `detail` up to 600 (may be empty). A corrected note counts as freshly remembered in detail (`blur` goes back to 0). Pinned notes don't fade. Returns the note, as in `GET /api/memory`.

### `DELETE /api/memory/notes/{id}`

Hard delete: the note, its search entry, its embedding and its links to people, and anyone no other note mentions. No text is kept. Returns `{ "deleted": "note:12", "persona_id": "…" }`. From then on it is never on the character's mind again, even if a conversation was being remembered at that moment.

### `PATCH /api/memory/threads/{id}`

```jsonc
{ "revision": 1, "status": "resolved", "outcome": "Got the offer" }   // status: open | resolved | dismissed
{ "revision": 2, "due_on": "2026-10-29" }                              // or null to clear the date
```

A new date makes the thread askable again. Returns the thread.

### `POST /api/memory/boundaries` and `DELETE /api/memory/boundaries/{index}`

```jsonc
POST   { "persona_id": "frieren", "text": "my dad" }      // persona_id defaults to the current character
DELETE /api/memory/boundaries/0?persona_id=frieren&revision=7   // revision is optional but recommended
```

Things the character won't bring up unless the person does. Up to 20, at most 120 characters each; adding one that's already there changes nothing. Both return `{ persona_id, boundaries, revision }`. A boundary removed here stays removed even if a conversation being remembered at the time mentioned it.

### `PATCH /api/memory/settings`

```jsonc
{ "persona_id": "frieren", "enabled": false }   // → { "persona_id": "frieren", "enabled": false }
```

With memory off for a character, conversations with it aren't remembered and nothing remembered is brought up (no recalled notes or threads, no "last time we talked", no "oh wait"). Boundaries and what the character has said about itself still hold, and existing memories stay until removed. "Forget that" said in chat is still applied. Turning it back on brings existing memories back into play.

### `DELETE /api/memory?persona_id=…`

Forget everything about the person with this character. The body must repeat the id: `{ "confirm": "frieren" }` (otherwise 422 `confirmation_required`). Removes notes, people, threads, canon, the relationship (boundaries and closeness included), the mood, and the transcripts of every conversation with that character, the current one too (a reply in progress stops). Conversations waiting to be remembered are dropped. The memory setting and spend totals stay. Returns `{ persona_id, forgot: { notes, threads, canon, entities, relationship, character_state, conversations } }`.

### `GET /api/memory/export?persona_id=…`

Everything the character remembers as a JSON download (`chatty-memory-<persona>.json`): relationship, all notes, threads of every status, people with aliases, canon. No transcripts.

## Asking in chat

"Forget that", "forget I said it", "don't bring up my dad", "stop mentioning her", "bhool ja", "papa ke baare mein mat bolna" are noticed as they're sent. The character acknowledges in the moment ("got it") and brings nothing up on that turn. The request itself is applied when the conversation is remembered: a forget removes the notes and threads it covers (unless they were edited in the UI since), and "don't bring up X" becomes a boundary. Until then the message has `memory_request: "pending"` and `requests_pending` counts it. A plain "forget it" (never mind) is not treated as a request. The UI is the reliable path: it applies at once.

## `GET /api/messages/{id}/memory`

"Why did this come up?" for one reply, on request only:

```jsonc
{
  "message_id": 88, "persona_id": "frieren",
  "items": [
    { "ref": "thread:3", "type": "thread", "status": "present", "thread": { /* as in GET /api/memory */ } },
    { "ref": "note:12", "type": "note", "status": "forgotten" }   // deleted since; no text
  ]
}
```

Never includes prompt text or model reasoning. Canon (what the character said about itself) is always in play and isn't listed per reply.

## `GET /api/events`

One server-sent event stream for the whole app (`EventSource("/api/events")`). Events carry ids, counts and states, never memory or message text; fetch what you need to show. A `: keep-alive` comment is sent every 15 seconds; a slow reader may miss events, so refetch state after a reconnect.

- **`usage`** — `{ call, overall }`, as in the [usage API](usage.md). The first event on connect is a `usage` with `call: null` and the current totals.
- **`consolidation`** — a finished conversation was remembered, or not: `{ persona_id, session_id, status, added: { notes, threads, canon }, forgot }`, with status `done`, `skipped` (small talk, memory off, or forgotten meanwhile) or `failed`. Good for a quiet "✎ Frieren will remember 2 things".
- **`memory_changed`** — `{ persona_id, reason, refs }`, reason `consolidated`, `edited`, `deleted`, `thread`, `boundaries`, `settings` or `forgot_everything`; `refs` names the items when known. Refetch `GET /api/memory` if it's open.
- **`care_notice_dismissed`** — `{ id }`.

`/api/usage/stream` (only `overall` then `call` events) stays as an alias until the frontend moves over.

## What the backend guarantees

- Vividness always comes with a text label (`vividness_label`), never only a number.
- Counts and states (`notes`, `pending`, `requests_pending`, `memory_refs`, `enabled`) come from the server; the UI never has to infer memory use from a reply's wording.
- After a deletion (or forget everything) returns 200, the item is never on the character's mind again, even if a consolidation was running: its writes to a changed or deleted item are rejected by revision, and a full forget moves an epoch that discards the whole result.
- The UI never needs to show a running cost for a reply still in progress (unchanged).

## `GET /api/diagnostics`

Adds `late_recall: {model, searches, surfaced, last_ms}` (or `null` without embeddings) and `recall: {samples, p50_ms, p95_ms}` (time spent choosing memories before a reply) next to the models and background job counts. Metadata only.
