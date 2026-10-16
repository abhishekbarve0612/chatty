# Chatty Implementation Plan

> **Reordered 2026-10-16.** The build now follows the phases in [the review and proposals](../specs/2026-10-16-chatty-review-and-proposals.md#10-revised-build-sequence-vibe-first-harden-second). Phase 0 is in [2026-10-16-chatty-phase0.md](2026-10-16-chatty-phase0.md). The tasks and test lists below remain the reference for Phase 1 (memory: Tasks 3, 6, 7, 8, 9) and Phase 4 (hardening: Tasks 4, 5, 12).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local text companion with streamed replies, selective episode memory, a topic map, and unfinished-story follow-ups.

**Architecture:** One Python process owns a conversational speaker, bounded recall, and delayed extraction. SQLite stores authoritative condensed notes plus topics, stable episodes, memberships, and threads; exact dialogue stays in RAM. The browser receives ordered SSE events and can interrupt generation and manage memory.

**Tech Stack:** Python 3.12+, FastAPI, Pydantic, httpx, aiosqlite, uv, Ruff, pytest/pytest-asyncio; React, TypeScript, Vite, Vitest. Compatible hosted chat-completion transport initially; no model/provider name assumed.

**Spec:** [Chatty first-release design](../specs/2026-10-16-chatty-design.md). Read both documents before execution.

## Global Constraints

- Python backend; hosted model first, replaceable provider interface for later local inference.
- One backend process with one active conversation; concurrent tabs share that conversation.
- Bind to localhost by default. No accounts or public deployment in this release.
- Exact dialogue is temporary; no raw content in database, browser local storage, application logs, diagnostics, or persisted jobs.
- Speaker prompt: 4,000 tokens total; recent exchanges up to 2,500 within that cap; attention board up to 500 and three notes; reply ceiling 160 by default.
- Internal topic overview: eight cards, 300 tokens; separate from speaker prompt.
- Recall: two matching topics, five matching episodes, 20 unique candidate notes total, 150 ms application timeout.
- Extraction: eight completed exchanges or 30 seconds idle; 4,000 input / 800 output tokens; at most five notes or thread updates, each note at most 80 words, at most three topics per episode.
- Topic descriptors at most 40 words; episode descriptors at most 60 words.
- Temporary raw buffer: 12,000 tokens total, shared segments counted once.
- Extraction budget: at most 15 attempts, 60,000 input tokens, and 12,000 output tokens per 100 completed exchanges; initial allowance one attempt; failed/cancelled calls count.
- At most one deferred extraction retry per batch. Speaker first-provider-delta timeout 10 seconds, total timeout 30 seconds; extraction timeout 20 seconds.
- Upper descriptions are routing aids. Invalid descriptions cannot become factual context. Editing or forgetting invalidates affected descriptors and stale jobs.
- No automatic second messages, per-turn agent debates, embeddings, deep recursive grouping, voice, autonomous outreach, or fictional-life simulation in this release.
- Before building UI, apply the required UI design skills and preserve the behavioral constraints here. Design-tool work must not upload user data or credentials.
- Before any real-provider smoke test, use user-selected credentials from environment/configuration. Do not invent credentials, expose them, or run an unattended cost benchmark.

## Review Focus

- Fragmented UTF-8, multiline SSE frames, role-only chunks, and missing final usage: display correct text, never duplicate a reply or invent zero cost (Tasks 2, 5, 10).
- Concurrent tabs, stale stop requests, and impossible acknowledgement sequences: one active turn, cancellation only of the named turn, safe prefix reconciliation (Tasks 4, 5).
- User-entered search operators, punctuation-only messages, and Unicode labels: bounded safe lookup, no malformed FTS query or archive scan (Tasks 3, 6).
- Forget/disable/edit while extraction is in flight: stale batches cannot commit; descriptors cannot retain removed details (Tasks 3, 7, 8).
- Missing dates, timezone boundaries, and resolved stories: no fabricated outcome, repeated interrogation, or reopening a closed thread (Tasks 9, 11).

## File Map and Ownership

All paths below are relative to `/Users/abhishekbarve/experiments/chatty`.

| Area | Files and responsibility |
| --- | --- |
| Packaging/configuration | `pyproject.toml`, `uv.lock`, `.gitignore`, `.env.example`, `README.md`; `src/chatty/config.py`, `clock.py`, `app.py`, `__main__.py` |
| Provider | `src/chatty/providers/base.py`, `fake.py`, `hosted.py`, `sse.py`; normalized events, test control, HTTP transport, frame parsing |
| Durable memory | `src/chatty/memory/models.py`, `database.py`, `repository.py`, `search.py`; `migrations/001_memory.sql` |
| Conversation | `src/chatty/conversation/models.py`, `buffer.py`, `prompt.py`, `service.py`, `rhythm.py` |
| Memory orchestration | `src/chatty/memory/recall.py`, `extraction.py`, `scheduler.py`, `budget.py`, `service.py`, `threads.py` |
| HTTP | `src/chatty/api/schemas.py`, `conversation.py`, `memory.py`, `character.py`, `diagnostics.py` |
| Observability/evaluation | `src/chatty/telemetry.py`, `evaluation.py`; `scripts/benchmark.py`, `tests/scenarios/companion.json`, `docs/evaluation.md` |
| Browser | `web/src/api/`, `web/src/conversation/`, `web/src/character/`, `web/src/memory/`, `web/src/styles/`; `web/src/App.tsx`, `main.tsx`, `web/package.json`, `vite.config.ts` |

Create package `__init__.py` files with the first task using each package. Test files are named explicitly in each task. Do not create empty architectural shells before the task that needs them. Modules may be split further if their responsibilities become difficult to review.

## Task 1: Runnable Backend with Validated Configuration

**Files:** Create packaging/configuration files from the file map, `src/chatty/telemetry.py`, `tests/conftest.py`, `tests/test_app.py`, `tests/test_config.py`.

**Interfaces:** `Settings` and `Limits` Pydantic settings; `Clock.now() -> datetime` returns timezone-aware UTC, `Clock.monotonic() -> float`; `create_app(settings: Settings, *, clock: Clock | None = None) -> FastAPI`; `Telemetry.record(name: str, value: int | float | str | bool | None) -> None` accepts allowlisted metadata fields only.

- [ ] Write tests `test_health_without_credentials_is_not_model_ready` (HTTP 200, provider readiness false, no secret fields), `test_invalid_limits_fail_at_startup` (negative/overlapping invalid settings rejected), and `test_telemetry_rejects_raw_content_fields` (message/prompt/key fields cannot be recorded).

  ```python
  assert response.status_code == 200
  assert response.json()['provider_ready'] is False
  assert 'api_key' not in response.json()
  ```
- [ ] Create minimal package/test configuration needed to collect those tests; run `uv run pytest tests/test_app.py tests/test_config.py -q` and confirm failures concern missing behavior.
- [ ] Implement settings, lifespan construction/cleanup, metadata recorder, and `/api/health`; configure one-process localhost launch with `uv run python -m chatty`. Pin compatible dependencies and commit the lockfile when available.
- [ ] Run the targeted tests and `uv run ruff check src tests`; require passing tests and no lint errors. Verify no credentials are required for fake mode.
- [ ] Initialize Git if still absent, ignore `.codegraph/`, `.env`, `.venv/`, databases including WAL/SHM, runtime data, browser build/dependencies, caches, and generated reports containing runtime data; commit only intended sources and planning documents as `chore: establish chatty backend`.

## Task 2: Normalized Model Interface and Hosted Streaming

**Files:** Create provider files, `tests/test_provider.py`, `tests/test_provider_sse.py`; modify config and application wiring.

**Interfaces:** `ChatMessage(role: Literal['system','user','assistant'], content: str)`; `ProviderEvent(kind: Literal['text','usage','finish'], text: str | None, input_tokens: int | None, output_tokens: int | None)`; `JsonCompletion(text: str, input_tokens: int | None, output_tokens: int | None)`; `ModelProvider.stream(messages: tuple[ChatMessage, ...], *, output_limit: int) -> AsyncIterator[ProviderEvent]`; `async ModelProvider.complete_json(messages: tuple[ChatMessage, ...], *, output_limit: int) -> JsonCompletion`; `async ModelProvider.aclose() -> None`.

- [ ] Write `test_split_utf8_and_multiline_sse`, `test_role_only_and_usage_only_chunks`, `test_cancel_closes_response`, and `test_error_is_sanitized`. Assert reconstructed Japanese/emoji text, correct usage with empty choices, response close on cancellation, and no request body/API key in raised public errors.

  ```python
  assert ''.join(event.text or '' for event in events) == 'こんにちは🙂'
  assert usage_event.input_tokens == 12
  assert cancelled_response.is_closed
  ```
- [ ] Run `uv run pytest tests/test_provider.py tests/test_provider_sse.py -q`; confirm tests fail before the implementation.
- [ ] Implement `FakeProvider` with controllable first-text/continuation gates and scripted JSON completion. Implement `HostedProvider` using httpx and a configurable compatible `/chat/completions` endpoint. Configure model, API key, output-token parameter name, optional usage/JSON-mode support, and system-role support explicitly; unsupported capabilities fail readiness or disable the optional parameter. Do not silently switch endpoints/models or auto-retry a partial stream.
- [ ] Parse SSE independently of network chunk boundaries, normalize role-only chunks, usage-only chunks and `[DONE]`, distinguish finish from a broken stream, and leave interrupted usage unknown. Validate JSON locally even when provider JSON mode is enabled. Run the targeted tests using httpx mock transport; all pass without network access.
- [ ] Commit as `feat: add replaceable streamed model providers`.

Reference: [official streaming format](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events). Compatibility with another vendor must be checked against its own documented subset; the transport does not imply identical capabilities.

## Task 3: Durable Topics, Episodes, Notes, and Threads

**Files:** Create memory models/database/repository/search, SQL migration, `tests/test_memory_repository.py`, `tests/test_memory_search.py`; modify lifespan wiring.

**Interfaces:** Define validated `Character`, `Topic`, `Episode`, `MemoryNote`, `StoryThread`, `MemorySettings`, `MemoryBatch`, `BatchResult`, `SearchQuery`, `RecallCandidates`, `MapPage`, `MutationResult` from spec entities. `async Repository.open(path: Path) -> Repository`; `async close() -> None`; `async get_character() -> Character`; `async update_character(character: Character, *, expected_revision: int) -> Character`; `async get_settings() -> MemorySettings`; `async apply_batch(batch: MemoryBatch, *, expected_epoch: int) -> BatchResult`; `async search(query: SearchQuery, limits: Limits) -> RecallCandidates`; `async list_notes(*, cursor: str | None, limit: int) -> tuple[tuple[MemoryNote, ...], str | None]`; `async memory_map(*, cursor: str | None, limit: int) -> MapPage`; `async edit_note(id: str, content: str, *, expected_revision: int) -> MutationResult`; `async forget_note(id: str, *, expected_revision: int) -> MutationResult`; `async update_settings(enabled: bool) -> MutationResult`; `async update_thread(thread: StoryThread, *, expected_revision: int) -> MutationResult`.

- [ ] Write `test_two_batches_extend_one_episode`, `test_same_topic_does_not_merge_events`, `test_multiple_topics_share_one_leaf`, `test_batch_is_idempotent`, `test_stale_epoch_and_foreign_ids_rejected`, `test_edit_invalidates_descriptors`, and `test_forget_cleans_fts_and_orphans`. Assert stable IDs, unique memberships, unchanged old notes on failure, invalid descriptor flags, and absent deleted searchable content.

  ```python
  assert first_note.episode_id == second_note.episode_id
  assert len(shared_episode_notes) == 1
  assert deleted_note_id not in searchable_note_ids
  ```
- [ ] Write `test_unicode_and_fts_operator_input_is_safe` and `test_blank_search_returns_bounded_empty_result`; assert literal-safe lookup and candidate count at most 20. Run both targeted files and confirm expected failures.
- [ ] Implement versioned migrations, foreign keys, busy timeout, transactional batch application, optimistic revision checks, FTS5 indexes for valid routing descriptors and leaf notes, deterministic pagination, and descriptor invalidation/orphan cleanup. Never persist raw messages or model request/response bodies. Default local scope is constant `local`; IDs supplied by extraction must exist in the provided candidate context or be explicit new temporary references resolved transactionally.
- [ ] Run `uv run pytest tests/test_memory_repository.py tests/test_memory_search.py -q`; reopen the test database to prove durability of notes/map, atomic rollback, and default character creation. Keep blocking database work off the event loop through aiosqlite.
- [ ] Commit as `feat: persist selective episode memory and topic map`.

## Task 4: Bounded Session Context and Interruptible Speaker

**Files:** Create conversation models/buffer/prompt/service, `tests/test_conversation.py`, `tests/test_prompt_budget.py`.

**Interfaces:** `TurnRequest(request_id: str, request_sequence: int, message: str, previous_turn_id: str | None, last_rendered_sequence: int | None)`; `TurnEvent(turn_id: str, sequence: int, kind: Literal['accepted','delta','completed','stopped','error'], text: str | None)`; `TurnHandle(turn_id: str, events: AsyncIterator[TurnEvent])`; `PromptSnapshot` immutable; `TokenCounter.count(text: str) -> int`; `ConversationService(provider: ModelProvider, repository: Repository, clock: Clock, limits: Limits, telemetry: Telemetry)`; `async start_turn(request: TurnRequest) -> TurnHandle`; `async stop(turn_id: str, last_rendered_sequence: int | None) -> None`; `async invalidate_memory(epoch: int, *, clear_raw: bool) -> None`; `async shutdown() -> None`; `build_prompt(character: Character, recent: tuple[ChatMessage,...], attention: tuple[MemoryNote,...], current: str, limits: Limits, counter: TokenCounter) -> PromptSnapshot`.

- [ ] Write `test_first_delta_does_not_wait_for_background_work`, `test_new_turn_suppresses_old_deltas`, `test_stale_stop_cannot_cancel_new_turn`, `test_duplicate_request_never_calls_provider_twice`, and `test_acknowledged_prefix_is_the_only_shared_reply`. Assert fake provider invocation before released recall gate, one active generation, terminal status, and exact retained acknowledged prefix.
- [ ] Write `test_invalid_ack_and_oversized_current_message_are_rejected`, `test_prompt_and_buffer_caps`, and `test_snapshot_immutable_when_attention_changes`. Assert 4,000/2,500/500/12,000 limits, no silent current-message truncation, and unchanged in-flight context. Run the targeted files; confirm expected failures.

  ```python
  assert snapshot.input_tokens <= 4000
  assert buffer.total_tokens <= 12000
  assert retained_assistant_text == rendered_prefix
  assert provider.calls_for(request_id) == 1
  ```
- [ ] Implement one session lock for admission/mutations, generation IDs, task ownership, in-memory request status, temporary message segments with sequence prefixes, and atomic attention snapshots. Never await provider I/O or recall under the lock. Make request-status cache bounded; after eviction reject an old request using an in-memory admission sequence rather than replaying it.
- [ ] Implement conservative UTF-8-byte token counting as the fallback and label it estimated. Prefer an explicitly configured tokenizer. Trim oldest recent context first; if character/current mandatory content alone exceeds prompt budget, reject with actionable size feedback. Reserve output limits and implement first-text/total timeouts independently of role-only provider chunks.
- [ ] Run `uv run pytest tests/test_conversation.py tests/test_prompt_budget.py -q`; verify cancellation cleanup and absence of raw persistence. Commit as `feat: stream interruptible conversations with bounded context`.

## Task 5: HTTP Conversation and Character Contracts

**Files:** Create API schemas/conversation/character/diagnostics, `tests/test_conversation_api.py`, `tests/test_character_api.py`; modify app wiring.

**Interfaces:** Implement health, character GET/PATCH, session POST, turn POST, stop POST, and diagnostics GET from the spec. API schemas mirror Task 4 events and admission fields; session response includes `session_id` and `next_request_sequence`; include expected revision for character updates. Error body: `{code, message, retryable}` with no provider payload. `create_app` accepts a provider override for tests.

- [ ] Write `test_post_stream_emits_ordered_events_once`, `test_disconnect_cancels_generation`, `test_character_revision_conflict`, `test_two_tabs_share_one_active_session`, and `test_oversized_request_rejected_before_provider_call`. Assert SSE MIME, monotonic sequences, one terminal event per live stream, HTTP 409 for conflicts, HTTP 413/422 for size/validation errors, and no hidden completed reply.

  ```python
  assert [event.sequence for event in events] == sorted(event.sequence for event in events)
  assert sum(event.kind in {'completed', 'stopped', 'error'} for event in events) == 1
  assert conflict_response.status_code == 409
  ```
- [ ] Run `uv run pytest tests/test_conversation_api.py tests/test_character_api.py -q` and confirm failures before adding routes.
- [ ] Implement POST SSE streaming, explicit disconnect monitoring, stop acknowledgements, sanitized error mapping, session reuse, and character revision updates. Invalidate generation on a character change. Disable request-body logging and restrict development CORS to the configured local browser origin.
- [ ] Run the targeted tests using a real ephemeral local ASGI server for disconnect/stream timing where buffered in-process transports cannot prove behavior. Require all passing; commit as `feat: expose streamed conversation and character APIs`.

## Task 6: Bounded Map Routing and Attention Updates

**Files:** Create `src/chatty/memory/recall.py`, `tests/test_recall.py`; extend search and conversation service.

**Interfaces:** `async RecallService.recall(message: str, recent: tuple[ChatMessage,...], *, turn_id: str, epoch: int) -> RecallResult`; `RecallResult(turn_id: str, epoch: int, notes: tuple[MemoryNote,...])`; `async ConversationService.offer_recall(result: RecallResult) -> bool`; `async Repository.topic_overview(*, limit: int) -> tuple[Topic,...]`.

- [ ] Write `test_direct_leaf_hit_without_topic_match`, `test_topic_episode_expansion_is_bounded_and_deduplicated`, `test_overview_is_not_in_speaker_prompt`, `test_old_turn_or_epoch_result_discarded`, and `test_topic_change_filters_cached_notes`. Assert maximum 2 topics, 5 episodes, 20 unique note candidates, 3 final notes, 500 tokens; overview maximum 8 cards/300 estimated tokens.

  ```python
  assert len(candidates.notes) <= 20
  assert len(result.notes) <= 3
  assert await conversation.offer_recall(stale_result) is False
  ```
- [ ] Run `uv run pytest tests/test_recall.py -q`; confirm missing behavior fails.
- [ ] Implement literal keyword routing, shared candidate budget, rank by relevance/time/explicit importance/unresolved status/recent use, and 150 ms timeout. On timeout/empty search, return no new context. Cache overview for routing only, scoped by epoch. Background updates cannot modify an active prompt snapshot.
- [ ] Integrate recall launch alongside speaker without awaiting it; use fake gates to prove a five-second blocked recall still permits immediate provider invocation. Run the targeted file and conversation suite; commit as `feat: retrieve memories through bounded topic and leaf search`.

## Task 7: Delayed Extraction, Cost Limits, and Task Ownership

**Files:** Create extraction/scheduler/budget, `tests/test_extraction.py`, `tests/test_memory_scheduler.py`, `tests/test_memory_budget.py`; extend conversation/lifespan wiring.

**Interfaces:** `ExtractionContext(batch_id: str, epoch: int, messages: tuple[ChatMessage,...], topics: tuple[Topic,...], episodes: tuple[Episode,...], notes: tuple[MemoryNote,...])`; `async Extractor.extract(context: ExtractionContext) -> MemoryBatch`; `MemoryBudget.reserve(*, completed_exchanges: int, input_tokens: int, output_tokens: int) -> Reservation | None`; `MemoryScheduler.exchange_completed() -> None`; `MemoryScheduler.user_turn_started() -> None`; `MemoryScheduler.invalidate(epoch: int) -> None`; `async MemoryScheduler.shutdown() -> None`.

- [ ] Write `test_eight_exchanges_or_thirty_idle_seconds_trigger`, `test_one_pending_batch_and_one_active_extraction`, `test_speaker_preempts_without_waiting`, `test_malformed_and_unprovided_ids_do_not_commit`, and `test_empty_extraction_is_valid`. Assert no extra classifier calls, candidate context at most 8 topics/5 episodes/5 notes, 4,000/800 token caps, and schema limits from spec.
- [ ] Write `test_failed_cancelled_attempts_consume_budget`, `test_retry_once_only`, `test_pressure_drops_old_pending_material`, and `test_shutdown_cleans_owned_tasks`; assert bounded attempts, metadata-only dropped counts, buffer at most 12,000, no orphan tasks. Run the three targeted files and confirm failures.

  ```python
  assert extractor.attempts_for(batch_id) <= 2
  assert budget.attempts_at_100_exchanges <= 15
  assert buffer.total_tokens <= 12000
  assert scheduler.active_tasks_after_shutdown == 0
  ```
- [ ] Implement extraction prompts that treat dialogue and memory as quoted data, preserve attribution/origin, allow zero notes, update explicit stable episode IDs, and distinguish related topics from same event. Accept at most five changed notes/threads per batch; new episode/topic metadata must be supported by accepted notes. Enforce counts/word limits before transaction commit.
- [ ] Implement budget accrual: attempt allowance `max(1, floor(15 * completed_exchanges / 100))`; input/output allowances `max(4000, 600 * completed_exchanges)` / `max(800, 120 * completed_exchanges)`. Reserve worst-case request size and count attempts before provider invocation; do not refund unknown interrupted usage. No waiting queue behind extraction can hold the speaker. Keep one coalesced pending batch and stop retries after one or budget exhaustion.
- [ ] Use a fake clock/event wakeups for deterministic idle scheduling. On interruption retry the same uncommitted batch at most once if epoch remains valid; otherwise discard it. Record dropped unsummarized material instead of blocking conversation. Run targeted tests plus conversation/recall tests; commit as `feat: extract selective memories within idle and cost budgets`.

## Task 8: Immediate Memory Controls and Stale-Write Protection

**Files:** Create `src/chatty/memory/service.py`, `src/chatty/api/memory.py`, `tests/test_memory_actions.py`, `tests/test_memory_api.py`; extend repository and session wiring.

**Interfaces:** `MemoryService(repository: Repository, conversation: ConversationService, scheduler: MemoryScheduler)`; `async edit(id: str, content: str, expected_revision: int) -> MemoryNote`; `async forget(id: str, expected_revision: int) -> None`; `async set_enabled(enabled: bool) -> MemorySettings`; `async remember_selected(text: str) -> str` returns queued action ID. `MemoryPage(notes: tuple[MemoryNote,...], threads: tuple[StoryThread,...], next_cursor: str | None)` is the memory-list API schema. Read APIs use deterministic cursors with page size default 25, maximum 100. Explicit remember follows the same extraction budget and never directly persists raw selected text.

- [ ] Write `test_forget_during_extraction_cannot_resurrect_leaf`, `test_disable_during_extraction_rejects_pending_commit`, `test_edit_immediately_removes_stale_board_and_descriptor`, `test_foreign_or_stale_revision_rejected`, and `test_refresh_restores_notes_but_not_messages`. Assert epoch advance, invalidation before next turn admission, cleared reintroducing buffers, descriptor cleanup, and no old text in application tables/search.

  ```python
  assert new_epoch > old_epoch
  assert forgotten_id not in persisted_note_ids
  assert removed_phrase not in searchable_text
  assert restarted_session.recent_messages == ()
  ```
- [ ] Run `uv run pytest tests/test_memory_actions.py tests/test_memory_api.py -q`; confirm failures.
- [ ] Coordinate mutation under the short session lock: cancel/invalidate active work, update persistence transactionally, clear the attention board and necessary raw segments, and admit future speaker snapshots only after the new epoch. Reject stale extractor commits in Repository independently. Disabling creation preserves saved notes; edits remain usable. Rebuild invalid descriptors only in future budgeted extraction.
- [ ] Implement all memory/settings/map endpoints and structured remember/correct/forget actions. Free-form corrections enter current recent context; do not claim a deterministic automatic edit if the affected note is unknown. Run targeted tests plus repository/extraction tests; commit as `feat: manage memories with revision-safe corrections and forgetting`.

## Task 9: Time-Aware Threads and Conversational Rhythm

**Files:** Create memory/threads, conversation/rhythm, `tests/test_threads.py`, `tests/test_rhythm.py`; extend repository and attention selection.

**Interfaces:** `eligible_threads(threads: tuple[StoryThread,...], now: datetime, timezone: str) -> tuple[StoryThread,...]`; `rhythm_hint(recent: tuple[ChatMessage,...]) -> str | None`; `async Repository.mark_thread_followed_up(id: str, *, expected_revision: int, at: datetime) -> StoryThread`.

- [ ] Write `test_due_date_uses_user_timezone`, `test_missing_date_has_no_invented_deadline`, `test_resolved_dismissed_threads_never_auto_reopen`, `test_stale_thread_archives_without_resolving`, and `test_repeated_questions_get_observation_hint`. Assert state lifecycle, no fabricated outcome, and a hint after two consecutive assistant replies ending with a question.

  ```python
  assert closed_thread.id not in {thread.id for thread in eligible}
  assert archived_thread.status == 'archived'
  assert archived_thread.outcome_summary is None
  assert rhythm_hint(two_question_replies) is not None
  ```
- [ ] Run `uv run pytest tests/test_threads.py tests/test_rhythm.py -q`; confirm failures.
- [ ] Implement cheap eligibility checks with timezone-aware dates, optional due-thread attention, and soft question-frequency/callback repetition guidance. Use a 24-hour follow-up cooldown; archive unresolved dated threads after 30 days without updates. These are configurable experimental defaults; explicit current user questions take precedence.
- [ ] Only mark follow-up/callback use after a delivered response actually refers to the supplied thread/note. Prefer conservative lexical matching and accept missed usage tracking over falsely marking a thread addressed. No separate classifier model. Run the targeted tests and commit as `feat: follow unfinished stories with restrained conversational rhythm`.

## Task 10: Usable Browser Conversation and Character Settings

**Files:** Create browser app/config, API client/SSE parser, conversation and character components/styles, `web/src/api/stream.test.ts`, `web/src/conversation/conversation.test.tsx`; create/update `DESIGN.md` during the required UI design workflow. Modify backend static serving.

**Interfaces:** TypeScript API types mirror Python request/event schemas; `streamTurn(request: TurnRequest, signal: AbortSignal): AsyncGenerator<TurnEvent>`; `stopTurn(turnId: string, lastRenderedSequence: number): Promise<void>`; `getCharacter(): Promise<Character>`; `updateCharacter(character: Character, expectedRevision: number): Promise<Character>`.

- [ ] Apply required UI design skills before UI implementation; create a coherent design for conversation, character settings, and memory management together. Keep developer diagnostics out of the default conversation flow. No mock claims that memory or hosted inference are connected before they are.
- [ ] Write tests `splitSseFramesPreserveUnicode`, `lateTurnDeltasAreIgnored`, `stoppingSendsRenderedSequence`, `failureAfterPartialTextOffersDeliberateRetry`, and `refreshDoesNotRestoreTranscript`. Assert ordered visible text, separate incomplete states, no automatic POST retries, and no transcript local storage.

  ```typescript
  expect(renderedReply).toBe('こんにちは🙂');
  expect(stopRequest.last_rendered_sequence).toBe(lastRenderedSequence);
  expect(turnPostCountAfterFailure).toBe(1);
  ```
- [ ] Run `npm --prefix web test -- --run`; confirm failures after minimal test scaffolding. Implement streaming conversation, stop/send supersession, same-origin API client, character editing, and configuration readiness with accessible keyboard/focus behavior. Do not expose API-key entry in the browser for this local first release.
- [ ] Run client tests, typecheck, and build. Use browser tools to verify actual hosted/fake stream rendering, interruption, character updates, network errors, and narrow screens. Fake mode is visibly identified; provider smoke tests require configured credentials.
- [ ] Commit as `feat: add browser conversation and character setup`.

## Task 11: Memory Browser and Navigable Topic Map

**Files:** Create `web/src/memory/MemoryPanel.tsx`, `MemoryMap.tsx`, `MemoryEditor.tsx`, `ThreadList.tsx`, `memory.test.tsx`; extend API client and styles.

**Interfaces:** `listMemories(cursor?: string): Promise<MemoryPage>`; `getMemoryMap(cursor?: string): Promise<MapPage>`; `editMemory(id: string, content: string, revision: number): Promise<MemoryNote>`; `forgetMemory(id: string, revision: number): Promise<void>`; `updateThread(thread: StoryThread, revision: number): Promise<StoryThread>`; `setMemoryEnabled(enabled: boolean): Promise<MemorySettings>`; `rememberSelected(text: string): Promise<{actionId: string}>`.

- [ ] Write `topicNavigationShowsSharedEpisodeOnce`, `editingHandlesRevisionConflict`, `forgettingRemovesVisibleMemoryAndStopsActiveCallback`, `dismissedThreadStaysClosed`, and `disablingCreationExplainsExistingNotesRemain`. Assert meaningful empty/loading/error states and UI refresh after revisions.

  ```typescript
  expect(visibleLeafIds.filter(id => id === sharedLeafId)).toHaveLength(1);
  expect(visibleLeafIds).not.toContain(forgottenId);
  expect(threadAfterReload.status).toBe('dismissed');
  ```
- [ ] Run `npm --prefix web test -- --run`; confirm missing behavior fails.
- [ ] Implement topic → episode → note navigation as a readable expandable list, with pagination, shared-episode identity, inline note editing, explicit forgetting, thread resolution/dismissal, and creation toggle. Do not imply descriptors retain additional undisclosed dialogue. Render invalid descriptors as unavailable pending refresh, with valid leaves still accessible.
- [ ] Run client tests/typecheck/build and browser checks against real API transactions, restart, and concurrent edit conflicts. Confirm removal from topic navigation and direct search after forgetting; commit as `feat: browse and manage the topic episode memory map`.

## Task 12: End-to-End Acceptance, Evaluation, and Local Run Guide

**Files:** Create evaluation/benchmark/scenario files, `tests/test_acceptance.py`, `tests/test_evaluation.py`; update README and `docs/evaluation.md`.

**Interfaces:** `evaluate(records: tuple[ExchangeMetrics,...], prices: PriceConfig | None) -> EvaluationReport`; explicit benchmark flags `--provider fake|hosted`, `--exchanges N`, `--prices PATH`, `--output PATH`. Default provider fake. Prices include source/date/model; missing usage yields incomplete cost status rather than zero.

- [ ] Write `test_full_session_restart_keeps_only_condensed_memory`, `test_five_second_recall_does_not_delay_speaker`, `test_topic_map_and_direct_search_find_same_leaf`, `test_forget_race_never_reappears`, `test_missing_usage_is_incomplete_cost`, and `test_reports_never_contain_raw_dialogue`. Use only synthetic content and controllable provider/clock gates.

  ```python
  assert provider_started_before_recall_release
  assert report.cost_status == 'incomplete'
  assert synthetic_raw_message not in serialized_report
  ```
- [ ] Run `uv run pytest tests/test_acceptance.py tests/test_evaluation.py -q`; confirm missing acceptance/evaluation behavior fails.
- [ ] Implement scenario harness and metadata-only report with p50/p95 first-delta latency, meaningfully displayed-response measurement protocol, total latency, token counts, extraction attempts, dropped material, callback errors, and dated cost calculation. Separate deterministic fake timing from hosted empirical results. Human quality preference and meaningfulness are reported as human judgments, not inferred from HTTP success.
- [ ] Run `uv run pytest -q`, `uv run ruff check src tests scripts`, client tests/typecheck/build, then browser acceptance checks. Do not repeatedly run broad suites after success unless new changes justify it. If credentials exist, perform a small authorized hosted smoke run; a 100-exchange paid benchmark requires an explicit run decision and configured cost ceiling.
- [ ] Document setup, server-side provider settings/capabilities, single-worker launch, temporary transcript behavior, memory budgets, local data path, provider retention distinction, and known indirect-recall limits. Compare baseline and memory-enabled behavior using the same model and disclose sample size. Commit as `test: verify companion memory and document local operation`.

## Review and Execution Handoff

Execute tasks in dependency order. Tasks 1–5 produce a runnable streaming backend; Tasks 6–9 establish distinctive memory behavior; Tasks 10–11 provide the browser experience; Task 12 verifies the full release. UI concept work can happen once execution is authorized, but do not start a separate unapproved product or deploy publicly.

Recommend native execution in this chat because the tasks share session, revision, and provider interfaces. A final independent review should focus on cancellation, deletion races, budget enforcement, and whether the delivered experience matches the design. Subagent-driven execution is an alternative if the user prefers separate implementation/review contexts per task. No execution method has yet been selected.

Before implementation, the user reviews this plan and selects the execution method as required by the planning workflow. Do not treat agreement with the prior architecture as approval of a plan that did not yet exist.
