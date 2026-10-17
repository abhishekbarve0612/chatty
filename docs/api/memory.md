# Memory API

What each character remembers about the person, and how the frontend can show it. Memory is read-only in this release; editing, pinning, forgetting and boundaries arrive in Phase F of the [roadmap](../superpowers/plans/2026-10-17-chatty-memory-roadmap.md).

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
  "enabled": true,                 // always true until memory settings exist (Phase F)
  "notes": 4,                      // for the current character
  "threads_open": 1,
  "last_consolidated_at": "2026-10-19T20:41:00+00:00",   // or null
  "pending": false,                // a finished conversation is still being remembered
  "closeness_level": "new"         // new | friendly | close
}
```

Messages in `/api/state` carry `memory_refs`: the memories that reply drew on, as ids such as `"note:12"` or `"thread:3"`. The same list arrives on the `completed` stream event. It is empty for most replies. It is meant for a later "why did this come up?" view (Phase F) and is hidden by default.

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
    "closeness": 0.31, "closeness_level": "friendly"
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
    "recall_count": 1, "last_recalled_at": "…", "created_at": "…"
  }],
  "next_before_id": null,
  "threads": [{
    "id": 3, "summary": "Razorpay interview", "due_on": "2026-10-22",
    "status": "open",                 // open | asked | resolved
    "ready": true,                    // due and not asked about in the last day
    "outcome": null, "last_asked_at": null
  }],
  "people": [{ "id": 1, "kind": "person", "name": "Priya", "relation": "sister" }],
  "canon": [{ "id": 2, "kind": "opinion", "content": "Thinks design rounds are theatre", "created_at": "…" }]
}
```

Notes are newest first. Show vividness with its label (text), not only as opacity or color.

## `GET /api/diagnostics`

Adds `late_recall: {model, searches, surfaced, last_ms}` (or `null` without embeddings) and `recall: {samples, p50_ms, p95_ms}` (time spent choosing memories before a reply) next to the models and background job counts. Metadata only.
