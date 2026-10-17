# LLM usage and cost API

Every request the app makes to a language model is recorded in one call log, whatever triggered it:

- **Direct replies** (`kind: "reply"`): a character answering a message. These are *foreground* calls.
- **Background work** (any other kind): memory consolidation, conversation summaries, character life updates, and anything added later.

Each entry records:

- kind, and whether it ran in the background
- outcome and error code
- duration and effort
- model
- the four token counts
- the estimated cost

No prompt or reply text is ever stored. The log is kept permanently, even after the conversation it came from has faded.

Costs are estimates at Anthropic list prices as of the date in `prices.as_of`. They are not a bill.

All endpoints are served by the local Python app (default `http://127.0.0.1:8000`).

## Common shapes

### Totals

Every summary number uses the same object.

```jsonc
{
  "key": "reply",            // the group's value (kind, model, day…); null when not grouped
  "calls": 12,               // number of LLM requests
  "usd": 0.0213,             // estimated spend; a lower bound if incomplete > 0
  "uncached_usd": 0.0391,    // what the same calls would cost without prompt caching
  "saved_usd": 0.0178,       // max(0, uncached_usd - usd)
  "avg_usd": 0.0018,         // usd / calls
  "incomplete": 1,           // calls whose cost is a lower bound or unknown (stopped early, unpriced model)
  "completed": 10, "stopped": 1, "failed": 1,   // outcome counts ("failed" = error or declined)
  "input_tokens": 940,       // uncached prompt tokens
  "cache_write_tokens": 664,
  "cache_read_tokens": 7300,
  "output_tokens": 610,      // includes any thinking tokens
  "avg_duration_ms": 1840,   // null if no durations recorded
  "first_at": "2026-10-16T07:51:54.438260+00:00",
  "last_at":  "2026-10-16T09:02:11.012000+00:00"
}
```

### Call

One logged request.

```jsonc
{
  "id": 3,
  "kind": "consolidation",
  "kind_label": "Memory consolidation",
  "background": true,
  "outcome": "completed",       // completed | stopped | error | declined | unrecorded (rows from before outcomes were logged)
  "error_code": null,           // e.g. "rate_limited", "provider_unreachable", "declined"
  "duration_ms": 2140,
  "effort": "low",
  "model": "claude-haiku-5-5",  // the model that was billed; with a fallback, the one that finished.
                                // Other providers' models are "provider:model" ("ollama:qwen3:8b")
  "session_id": null, "persona_id": null, "persona_name": null, "message_id": null,
  "created_at": "2026-10-16T07:51:54.951002+00:00",
  "status": "exact",            // exact | partial (lower bound) | unpriced | demo | unknown | free
  "usd": 0.000545,
  "uncached_usd": 0.000545,
  "input_tokens": 3200, "cache_write_tokens": 0, "cache_read_tokens": 0, "output_tokens": 450,
  "parts_usd": { "input": 0.00032, "cache_write": 0.0, "cache_read": 0.0, "output": 0.000225 }
}
```

How to read the cost fields:

- **`status: "partial"`**: the call was cut short before its output was reported. `usd` is the least it cost.
- **`usd: null`**: the cost is unknown. Show it as unknown, never as $0. That covers `unpriced` (a model with no known price) and `unknown` (the provider didn't report usage).
- **`status: "free"`**: a local model (Ollama), an OpenRouter `:free` model, or a provider listed in `CHATTY_FREE_TIER`. `usd` is 0, and tokens are shown when the provider reported them.
- Batched memory calls (`CHATTY_MEMORY_BATCH`) are priced at half the list rate (`batch_discount` in the price table).

## Endpoints

### `GET /api/usage/summary`

The whole picture, for a dashboard.

| Query | Meaning |
| --- | --- |
| `since`, `until` | Optional ISO times. Times without an offset use the app timezone (`CHATTY_TIMEZONE`). |
| `days` | How many days `by_day` covers (default 30, 1–366). |

```jsonc
{
  "generated_at": "…", "timezone": "Asia/Kolkata", "window": { "since": null, "until": null },
  "demo": false,                        // true in offline mode: tokens are estimates, nothing is billed
  "overall":    Totals,                 // everything
  "foreground": Totals,                 // direct message replies
  "background": Totals,                 // all background jobs
  "by_kind":      [Totals + { "label", "background", "description" }],
  "by_outcome":   [Totals],             // key: completed | stopped | error | declined
  "by_model":     [Totals],
  "by_character": [Totals + { "label" }],   // key: persona id, null for work tied to no character
  "by_day":       [Totals],             // key: "YYYY-MM-DD" in the app timezone, oldest first
  "kinds":  { "reply": { "label", "background", "description" }, … },  // every known kind, used or not
  "prices": { "as_of": "2026-10-16", "source": "https://…", "per_million_tokens": { model: { input, cache_write, cache_read, output } } }
}
```

Grouped lists are sorted by spend, highest first, except `by_day`, which is sorted by date.

### `GET /api/usage/calls`

The request log, newest first.

| Query | Meaning |
| --- | --- |
| `limit` | Page size, 1–500 (default 50). |
| `before_id` | The `next_before_id` from the previous page. |
| `kind`, `background`, `outcome`, `model`, `persona_id`, `session_id` | Exact-match filters. `background` is `true` or `false`. |
| `since`, `until` | Time window, as above. |

Response: `{ "items": [Call], "next_before_id": 41 }`. `next_before_id` is `null` on the last page.

### `GET /api/usage/calls/{id}`

A single Call. Returns 404 if there is none.

### `GET /api/usage/calls.csv`

The same filters as `/api/usage/calls`, returning every matching row as a CSV download for records.

### `GET /api/usage/stream`

Live spend, as server-sent events. Use `EventSource("/api/usage/stream")`. New code should use [`GET /api/events`](memory.md#get-apievents) (the same data as `usage` events, next to memory and care events); this path stays as an alias until the frontend moves over.

- **`event: overall`** arrives once on connect, with data `{ "all": Totals, "foreground": Totals, "background": Totals, "today": Totals }`.
- **`event: call`** arrives for every request recorded from then on, including background work nobody is looking at. Data: `{ "call": Call, "overall": { …same as above } }`.
- A `: keep-alive` comment is sent every 15 seconds.

### Per reply (already on the conversation stream)

The reply's terminal event on `POST /api/turns` (`completed`, `stopped` or `error`) carries:

- **`cost`**: that request's cost, plus `call_id` (its id in the log).
- **`spending`**: running totals, `{ conversation, character, today, all_time, background }` (each a Totals), plus `demo`.

This is the "what did this round cost" number. `GET /api/state` returns the same `spending` and a `cost` on each assistant message.

`cost_display` (`reply` | `total` | `off`, set with `PATCH /api/settings`) is a stored display preference for the UI. It defaults to `total`: a running total stays visible, and per-reply receipts are opt-in (`reply`). Logging never depends on it.

`GET /api/spending` is the older conversation-focused report used by the current Spending sheet. It still works, but new UI should use the endpoints above.

## Recording a new kind of model call (backend)

Background jobs wrap each model call so it is logged even when the job fails or is cancelled:

```python
async with conversation.spending.track("consolidation", session_id=session.id) as call:
    result = await provider.complete(...)
    call.usage = result.usage        # tuple[UsagePart, ...] from the provider
    call.effort = "low"              # optional
```

Add new kinds to `KINDS` in `src/chatty/spending.py` with a label, a `background` flag and a description. An unlisted kind is still logged, as background work.
