# Chatty: first-release design

Date: 2026-10-16
Status: approved direction, including the topic/episode memory map agreed on 2026-10-16. Amended by [the review and proposals](2026-10-16-chatty-review-and-proposals.md), which wins where the two disagree (notably: transcripts persist for a depth-based window, consolidation happens at conversation end, and the build is vibe-first).

## 1. Purpose and agreed requirements

Build an affordable conversational character with responsive delivery, a consistent personality, and selective continuity between visits. Conversation itself is the product. The character should react, joke, disagree playfully, listen, and occasionally follow up on something meaningful.

Confirmed by the user:

- Python backend.
- Hosted model first; keep the model connection replaceable for local inference later.
- Replies use currently available context without waiting for deeper recall or memory extraction.
- Durable memory contains condensed meaning rather than complete transcripts.
- Background work must have explicit cost and work limits.
- Plan before building.
- Stable episodes, topic membership, and a small topic index in the first version; deeper recursive grouping only as branches grow and evaluation justifies it.

Proposed first-release boundaries:

- A locally running browser app, text first, one local user and one editable character.
- One backend process with one active conversation; concurrent tabs share that conversation.
- Condensed memories and unfinished threads survive restarts. Exact messages do not.
- No accounts, public deployment, payments, voice, notifications, autonomous outreach, or character marketplace in this release.
- No autonomous fictional-life simulation or automatic second messages yet.

These are the first-release boundaries proposed in the reviewed design. Future releases can expand them after validating the core experience.

## 2. Architecture decision

Use one fast conversational model with a small application-managed scheduler. The same configured model may initially perform occasional extraction through a separate interface. Speaker and extractor configurations can differ later.

Alternatives considered:

| Approach | Benefit | Cost or limitation |
| --- | --- | --- |
| One model replies and manages memory during every turn | Few moving parts | Memory operations extend the reply path and compete with conversation |
| Speaker plus bounded background work — selected | Independent schedules, observable budgets, replaceable model | Requires explicit cancellation, revision checks, and buffer policy |
| Several autonomous agents collaborate on each reply | Flexible deliberation | More calls, latency, and opportunities for inconsistent character behavior |

Python suits asynchronous model requests, streaming, validation, and a small scheduler. Python does not itself guarantee inference speed. Local inference later belongs behind a separate service adapter so compute cannot block the API event loop.

### Proposed stack

| Layer | Choice | Reason |
| --- | --- | --- |
| Backend | Python 3.12+, FastAPI, Pydantic | Typed requests, validation, asynchronous HTTP and streaming |
| Model connection | Async HTTP client behind a provider interface | Configure endpoint, credentials, model, timeout, and output limits without coupling domain logic to a vendor |
| Persistence | SQLite, FTS5, asynchronous database access | Local deployment, transactions, inexpensive full-text retrieval |
| Scheduling | Application-lifespan asyncio tasks and bounded queues | Coordinate recall and delayed extraction without an external queue service |
| Browser client | React, TypeScript, Vite | Small interactive client with streaming and memory editing |
| Verification | pytest, async integration tests, browser interaction checks | Test scheduling invariants and the complete conversation flow |
| Project tooling | uv, Ruff, versioned SQL migrations | Reproducible dependencies and a small maintenance burden |

Use plain application code initially. A workflow framework, vector database, Redis, Celery, and graph database must each earn their place through a measured need.

## 3. First-release experience

### Character setup

Provide a default fictional character and allow editing its name, personality, fictional background, conversational style, and boundaries. Keep the character definition separate from user memory. An extractor cannot rewrite the personality.

### Conversation

The user opens the app, sends a message, and sees a streamed response. A stop control cancels generation. A new message supersedes any active response. The transcript is temporary and resets when the page or server session is reset; returning continuity comes from saved notes.

Show concise waiting, partial-response, stopped, and failure states. Avoid synthetic filler generated only to hide latency. Do not display internal recall or extraction messages in the conversation.

The character can give short reactions, observations, and playful disagreement. Advice is appropriate when invited. Reply length is a soft preference, with a configurable output ceiling. The system must not mechanically append a question to every reply.

### Memory and unfinished stories

A simple memory view shows saved notes and unfinished threads. Users can correct a note, forget it, mark a thread resolved or dismissed, and turn off future memory creation. An explicit “remember this” action queues a compact note request rather than saving an exact quote.

Example thread: “Interview on 2026-10-17; user apprehensive; outcome unknown.” On the next suitable visit after that date, it becomes eligible for a follow-up. Eligibility never invents an outcome or forces a question immediately on opening.

Changing retention settings must explain what happens to existing notes. Disabling new memory creation leaves existing notes available until the user removes them.

### Local operation

Bind to localhost by default and serve the browser client from the backend in the packaged local run. Keep provider credentials on the server. Public or multi-user hosting requires a later design for authentication, isolation, deployment, and data retention.

## 4. Runtime responsibilities

### Speaker

Inputs: immutable character definition revision, bounded recent exchanges, attention-board snapshot, and current message.

Output: streamed text plus transport status. It has no database tools, retrieval loop, or memory-writing authority. Recall and extraction never need to finish before its provider request starts.

### Attention board

An ephemeral, token-bounded set of useful context: a few eligible notes, an unfinished thread, and lightweight conversational state. It is not a running transcript or a second database.

Populate it from compact saved highlights when starting a session. Replace it atomically between generations. A response uses one snapshot throughout generation. Apply pending recall results only if their originating turn is still current and their memory revision is still valid.

Before constructing the next prompt, cheaply filter cached notes against the current subject and recent context. A due unfinished thread may remain eligible as an optional opening. Do not carry unrelated notes into a new topic simply because recall has not finished.

Question frequency and recently used callbacks are tracked with inexpensive heuristics over recent replies. Avoid a separate model call for tone classification. Heuristics are tunable and should not override explicit user intent.

Initial rhythm defaults: after two consecutive assistant replies ending with questions, suggest an observation or reaction. Thread follow-ups have a 24-hour cooldown; dated unresolved threads archive after 30 days without updates. Explicit user intent takes precedence. Mark a callback used only when delivered text actually references it; conservative lexical matching may miss a callback and must not mark unseen or undelivered callbacks as used.

### Recall worker

Run once per new user turn alongside the speaker. Use literal terms from the current message and a small amount of recent context to search topic labels, dates, and note text through FTS5. Escape query syntax; do not treat user text as a database query.

Retrieve a bounded candidate set and rank by text relevance, applicable time, explicit importance, unresolved status, and recent use. The first release searches topic/episode routing descriptions and specific notes/threads, with direct leaf lookup supported. Do not make a generative-model call for query rewriting or ranking in this release.

Return at most three notes under the attention budget. A correction, dismissal, or explicit forgetting request takes precedence over ranking. An empty result is valid. Cancel or discard stale jobs instead of letting them interrupt a new topic.

### Topic and episode map

Retain three kinds of structure: topics, stable episodes, and specific memory notes. A topic has a label, a few aliases, and a short routing description. An episode identifies one event or continuing story and has a short routing description. Notes retain the actual selected details. An episode can belong to several topics, so the structure is a small directed graph rather than a strict tree.

An extraction batch is a processing unit, not a memory category or a new hierarchy level. Several batches can update one episode; one batch can add notes to several episodes. Prefer reusing supplied episode/topic IDs when supported by the new material. Never merge episodes based only on a broad shared topic such as football.

At session start, load at most eight topic cards into an internal overview, capped at 300 tokens. The overview helps query routing and is not automatically added to the speaker prompt. Background recall searches topic/episode routing descriptions and leaf notes in parallel logical branches within one shared candidate/time budget. Expand at most two matching topics and five matching episodes; inspect at most 20 unique candidate notes overall. Search may jump directly to a leaf. No model call is needed at each branch.

The extraction call can assign notes to episodes and attach at most three topics to an episode. Reconcile only the bounded supplied candidate set. A topic routing description is at most 40 words; an episode routing description is at most 60 words. Labels and descriptions are navigational aids, never authoritative substitutes for the leaf notes.

Editing or deleting a leaf invalidates its episode description and cached topic cards in the same transaction. Recall can still use the remaining valid leaves, but cannot quote the invalid description. Rebuild only affected descriptions during a later budgeted extraction; no extra per-edit model call. Remove empty episodes and unsupported topic aliases/descriptions, and remove topics without remaining memberships. Do not preserve deleted facts in an upper summary.

Deeper recursive grouping is deferred. If later added, keep the selected leaf memories, build bounded upper summaries incrementally, cap traversal, support direct indexed retrieval, and apply the same revision/invalidation rules to ancestors. A larger archive alone does not establish that hierarchical traversal outperforms indexed search.

This first version may miss indirect references. Measure those misses before adding embeddings or model-assisted retrieval.

### Memory worker

Accumulate new exchanges in a temporary RAM buffer. Trigger extraction after a pause or batch threshold. Extract a few useful notes, preferences, or thread updates, or return nothing. Do not repeatedly summarize the entire history.

Each extraction request contains a bounded new segment, limited surrounding context, and at most eight topic cards, five existing episode descriptors, and five relevant existing notes for reconciliation, all within the extraction input cap. Validate the structured result before accepting it. Invalid results cannot become memories.

Use stable batch IDs for idempotency. Apply inserts, updates, topic memberships, episode changes, thread changes, and indexing changes in a transaction. Reject writes based on stale owner/character memory epochs or stale note revisions.

New turns cancel active extraction when practical and defer its retry until idle. Reserve model-request capacity for the speaker; local scheduling cannot guarantee capacity or cancellation inside a hosted provider. No synchronous waiting for cancelled extraction before replying.

Do not implement recurring maintenance that runs without new material. Expiration checks are cheap database operations. Expired threads become archived; elapsed time alone never marks them resolved.

### Scheduler

Own tasks through the application lifespan, track their completion, and clean them up at shutdown. Keep at most one speaker, one current recall, and one extraction task active. Pending work is coalesced or rejected within fixed bounds.

Do not attach memory extraction solely to a response-completion callback: long streams and failures must not define the lifetime of memory work. FastAPI BackgroundTasks alone is not the scheduler contract.

## 5. Conversation sequence and interruption

1. Validate message size, session, client request ID, and monotonically increasing client request sequence.
2. Under a short session lock, supersede the previous turn, capture the current revision, append the new message, and take an immutable prompt snapshot. Release the lock before any network operation.
3. Start speaker streaming and bounded recall independently.
4. Emit ordered stream events; accept deltas only for the active turn.
5. On completion, add the completed reply to the temporary window and update lightweight conversational counters. On interruption, retain only the text actually emitted, marked interrupted.
6. Recall may update the board for a subsequent generation, subject to turn and revision checks. It never changes an active generation.
7. The idle scheduler may extract a bounded memory batch if thresholds and budgets permit.

The client includes the last assistant event sequence it rendered when stopping or superseding a turn. Reconcile the temporary window to that acknowledged prefix so undelivered generated text is not treated as shared conversation. On an unacknowledged disconnect, conservatively exclude the incomplete reply from durable extraction.

Retrying an identical request ID never starts a duplicate model call. If the original stream is still active, return a conflict/status response. If it ended, report its terminal status without replaying a durable transcript. Keep a bounded recent request-status cache and an in-memory sequence high-water mark; an evicted request with an old sequence is rejected rather than replayed. Session creation/retrieval returns the next admissible sequence. A deliberate retry uses a new request ID and sequence. Concurrent tabs with the same sequence receive a conflict for the second admission.

## 6. Durable data and revision rules

| Entity | Retained fields |
| --- | --- |
| Character | ID, name, definition, style, revision |
| Topic | ID, scoped label/aliases, routing description, revision, descriptor-valid flag |
| Episode | ID, scoped title, routing description, timestamps, revision, descriptor-valid flag |
| Episode topic | Episode ID, topic ID; unique membership, foreign keys |
| Memory note | ID, owner/character scope, optional episode ID, kind, condensed content, topic labels, timestamps, origin kind, status, revision, importance, last-used time |
| Story thread | ID, related note, status, optional event date, timezone, outcome summary, last-follow-up time, revision |
| Memory control | Scope epoch and memory-enabled setting |
| Applied batch | Opaque batch ID and timestamp, bounded retention, no message content |

Note kinds: event, preference, shared reference. Origin kinds: user-reported, explicitly fictional, and inferred. Inferences must not silently become user-reported facts. Inferred notes are excluded from factual callbacks by default.

Thread states: upcoming, ready, resolved, dismissed, archived. Store concrete dates only when supported by conversation and timezone. Ambiguous dates remain absent; the character can ask naturally if necessary.

Use internal row revisions for consistency, not a permanent history of deleted or corrected content. Keep only opaque IDs/revisions needed to reject stale writes. Do not keep deleted note text in tombstones.

### Immediate corrections and forgetting

Memory-view edits and explicit structured actions update persistence immediately, advance the scope epoch, remove invalid board entries, and cancel outstanding memory work. Acquire the session lock before admitting a new speaker snapshot.

Free-form corrections are present in the recent-message context immediately, but reliable identification of the affected old note may need extraction. Do not claim arbitrary natural-language corrections are instantly resolved by ordinary string matching. Clear references may suppress an identified note conservatively; the memory view provides the deterministic edit path.

Forgetting also removes associated search entries, invalidates episode/topic descriptors, cleans up orphaned map entries, and clears potentially reintroducing temporary messages and pending batches in this single-session prototype. Cancel active generation before it can emit further callbacks. Memory mutations with an old epoch cannot commit.

An explicit deletion removes application-visible data and search content; it is not a guarantee of forensic erasure from storage media or provider retention systems.

## 7. Temporary buffers, persistence, and budgets

Initial settings are experiment defaults, not proven optima:

| Limit | Starting value |
| --- | --- |
| Speaker prompt | 4,000 tokens total, reserving room for current message and character |
| Recent conversation portion | Up to 2,500 tokens within total prompt cap |
| Attention board | Up to 500 tokens and three notes |
| Internal topic overview | Eight cards, 300 tokens; separate from speaker prompt |
| Reply output | 160 tokens by default, configurable for longer requested replies |
| Recall | Two matching topics, five matching episodes, 20 unique candidate notes total, 150 ms application timeout |
| Extraction trigger | Eight completed exchanges or 30 seconds idle with at least one unprocessed exchange |
| Extraction input/output | 4,000 / 800 tokens |
| Extraction result | At most five notes or thread updates; each note at most 80 words; at most three topics per episode |
| Temporary raw buffer | 12,000 tokens across recent, pending, and in-flight segments; count shared segments once |
| Extraction calls | At most 15 attempts per 100 completed exchanges; failed attempts count |
| Retry | At most one deferred extraction retry per batch, subject to the same budget |
| Call timeout | Speaker first provider delta 10 seconds; total reply 30 seconds; extraction 20 seconds |

Token accounting uses the configured model tokenizer when available. Until then, use a conservative estimator and label estimated usage. The adapter must handle provider context-limit rejection cleanly. Validate maximum message size before buffering; never silently truncate the current user message.

Also enforce a configurable session ceiling on background input/output tokens. Default background ceilings are 60,000 input and 12,000 output tokens per 100 completed exchanges, with an initial allowance of one extraction attempt. Rate allowance grows with completed exchanges and unused allowance carries within the session. These limits bound work, not a promised currency price.

On buffer pressure, preserve the recent conversational window and discard oldest unprocessed material that cannot be extracted within the budget. Increment a metadata-only dropped-material counter. Never block the reply indefinitely to save every memory.

Messages live only in RAM on the backend and in page memory on the client; do not use browser local storage for the transcript. Restart/crash can lose material not yet extracted. Graceful shutdown gets a bounded opportunity to finish an already permitted extraction, without a durability promise.

No raw messages in job payloads on disk, request logs, error traces, fixtures generated from real usage, or analytics. Hosted inference still transmits prompt material to the chosen provider; local non-retention does not describe the provider's retention policy. Setup should state this plainly.

## 8. API contracts

| Endpoint | Purpose |
| --- | --- |
| GET /api/health | Runtime and provider-configuration readiness; never expose credentials |
| GET/PATCH /api/character | Read/update the single character definition |
| POST /api/sessions | Create or return the local active session, without restoring raw history |
| POST /api/sessions/{id}/turns | Submit message and request ID; stream SSE through a fetch POST |
| POST /api/sessions/{id}/stop | Stop active turn and acknowledge last rendered sequence |
| GET /api/memories | List scoped condensed notes and threads |
| GET /api/memory-map | Paginated topics, episodes, and memberships; condensed content only |
| PATCH/DELETE /api/memories/{id} | Correct or forget a note with revision preconditions |
| PATCH /api/threads/{id} | Resolve/dismiss/update a thread with revision preconditions |
| POST /api/memory-actions | Explicit remember/correct/forget requests linked to selected content or note IDs |
| PATCH /api/memory-settings | Enable/disable future memory creation |
| GET /api/diagnostics | Local metadata-only timings, usage, queue and buffer counters |

SSE events: accepted, delta, completed, stopped, error. Each carries turn ID and event sequence; deltas carry text. A stream receives exactly one terminal event if the connection remains open. A closed connection cancels generation and must not produce a hidden completed assistant message.

The browser parses SSE framing over fetch rather than using EventSource for POST. Do not automatically reconnect by resubmitting the turn. Display a retry action after errors. Provider failures after partial output retain an explicitly incomplete reply; they never silently append a second generated answer.

## 9. Verification and acceptance

Deterministic tests with a controllable fake provider must establish:

- A recall job held for five seconds does not prevent speaker invocation or streaming.
- The current response uses a fixed context snapshot; fresh notes enter a later eligible generation.
- Late recall cannot overwrite the current board after a newer turn or revision.
- Stop, disconnect, and new-turn interruption suppress stale deltas and reconcile delivered text.
- Failed/malformed extraction preserves existing valid memories and consumes bounded attempts.
- Duplicate batch application is idempotent; note changes and search indexing commit together.
- Several batches can extend one stable episode; unrelated episodes sharing a topic remain separate.
- An episode can belong to several topics without duplicating its leaf notes.
- Topic routing and direct leaf search share one candidate/time budget.
- Corrections/deletion invalidate upper descriptions and remove orphaned map entries; stale summaries cannot reintroduce removed facts.
- Forgetting while extraction is active prevents recreation from that old batch.
- Natural-language correction limitations are visible in tests; structured correction is immediate.
- Upcoming threads become eligible on the right local date; resolved/dismissed threads do not reopen automatically.
- A restart preserves notes and threads but restores no exact transcript.
- Prompt, buffer, candidate, queue, and extraction budgets hold under long conversations and provider errors.
- No raw content appears in persisted application tables or default logs.

Browser checks cover setup, streaming, interruption, memory editing/deletion, thread dismissal, refresh, provider errors, and narrow-screen usability. Visual design is a separate implementation-stage task.

Benchmark the selected hosted model against the same model with recent-message context only. Use synthetic scenarios before inviting real users. Record model, region, network conditions, prompt size, cache warm/cold state, and number of samples.

Report p50/p95 time to first provider delta and first meaningful displayed response, total generation time, speaker/extraction input and output tokens, provider-reported usage completeness, and cost per 100 exchanges using a dated price configuration. App overhead and provider latency must be reported separately. Measure callback correctness, missed follow-ups, repetition, and user preference for the conversation.

The initial experience target is a first meaningful response within roughly 1–3 seconds under stated test conditions. It is a target to validate, not a guaranteed service level. Launching a public service requires separate concurrency and reliability targets.

## 10. Build sequence and stage exits

1. Foundation and streaming: reproducible Python project, typed provider interface, fake provider, one character, streaming API, cancellation, metadata-only diagnostics. Exit when delayed provider and interruption tests pass.
2. First usable conversation: browser client, editable character, hosted provider configuration, temporary recent context, stop/retry states. Exit when real streamed conversations work end to end and baseline timings are recorded.
3. Selective memory: migrations, FTS5, topics/episodes/memberships, attention board, bounded recall, delayed extraction, revision checks, memory management. Exit when restart, map consistency, malformed extraction, budget, and deletion-race scenarios pass.
4. Unfinished stories and rhythm: thread lifecycle, time-aware eligibility, repetition suppression, question-frequency guidance. Exit when synthetic conversations demonstrate appropriate callbacks and closure.
5. Evaluation and tuning: compare against baseline, tune model and limits, document costs and remaining quality failures. Exit when results support which distinctive features to retain.

Each stage should be usable before expanding scope. The detailed file-by-file implementation plan follows approval of this design.

Later candidates: deeper recursive grouping when branches grow and benchmarks justify it; embeddings if indirect recall misses justify them; additional cross-episode links if relationships improve callbacks; lazy fictional character state; voice with turn-taking; local inference; durable multi-user queues and Postgres for hosted deployment. None is required to validate the first release.

## 11. References and practical limits

- [FastAPI asynchronous requests](https://fastapi.tiangolo.com/async/): asynchronous I/O; CPU-heavy inference still needs isolation.
- [FastAPI SSE](https://fastapi.tiangolo.com/tutorial/server-sent-events/): HTTP event streaming, including POST usage. Select and lock a compatible dependency version during implementation.
- [Python asyncio task cancellation](https://docs.python.org/3.12/library/asyncio-task.html): task ownership, cancellation, timeouts.
- [SQLite FTS5](https://www.sqlite.org/fts5.html): full-text lookup and ranking; semantic matching is outside this first release.
- [LangMem delayed processing](https://langchain-ai.github.io/langmem/guides/delayed_processing/): precedent for deferring redundant memory work.
- [Letta sleep-time compute](https://www.letta.com/blog/sleep-time-compute/): precedent for separating conversation and memory maintenance; frequency affects token consumption.
- [RAPTOR](https://arxiv.org/abs/2401.18059): recursive summary trees for document retrieval; a research reference for later grouping, not evidence of lower companion-app latency or cost.

No particular model or cost estimate is approved by this document. Implementation will use a configurable hosted provider and a fake adapter for deterministic testing. Actual model selection requires credentials, current capabilities, dated prices, and measured conversational quality.
