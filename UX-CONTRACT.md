# Chatty frontend behavior contract

Status: shared-notebook direction implemented on `codex/notebook-ui`, based on Phase 0 at `26dcec9`. Runtime owners and integration changes are recorded below. Visual system: [DESIGN.md](DESIGN.md).

## Evidence and precedence

1. Current user request: plan the complete frontend UX and integrate the built mechanics.
2. Accepted [review and proposals](docs/superpowers/specs/2026-10-16-chatty-review-and-proposals.md), especially sections 8, 10, and 14.
3. Built [Phase 0 scope](docs/superpowers/plans/2026-10-16-chatty-phase0.md).
4. Verified API and runtime behavior in `src/chatty/app.py`, `conversation.py`, `store.py`, and `web/src/api.ts`.

The older design's RAM-only/refresh-reset policy is superseded. Current transcripts survive refresh/restart and expire after the approved depth-based window. No billing or public-account flow applies. Permanent memory deletion is future backend work and must never be simulated in the frontend.

## Canonical ownership map

| Capability | Original owner | Current shared owner | Contract |
| --- | --- | --- | --- |
| HTTP and stream events | `web/src/api.ts` | Same module, split only when useful | Actual Phase 0 endpoints/events; no silent replay |
| Message reduction | `web/src/chat.ts` | Same module | Pure updates, reactions attach to user message |
| Reply pacing | `web/src/player.ts` | Same module | One timing owner; cancellation flush matches server-kept text |
| Chat scroll | App's messages pane | `web/src/App.tsx` | Auto-follow near bottom, preserve manual scroll, Jump to latest |
| Buttons | App-local markup | `web/src/ui/Button.tsx` | Emphasis/intent variants, stable busy geometry, accessible names |
| Character choice | Native select | `web/src/preferences/Preferences.tsx` | Native action buttons with pressed state and confirmation; no custom listbox |
| Preferences | Header toggle | `web/src/preferences/Preferences.tsx` | Backend-owned native tap/hidden radios, confirmed state on failure |
| Drawer/dialog | None | `web/src/ui/Dialog.tsx` | Native modal right/bottom sheets and confirmation dialogs with focus restoration |
| Feedback | Local notice/meta | `web/src/ui/InlineNotice.tsx`, `App.tsx` | Inline actionable errors; shared polite status region |
| Form fields | Composer textarea | `web/src/App.tsx` | Labels, no native validation bubbles, preserved input on failure |
| Scrollbars/tokens | `web/src/styles.css` | Same canonical stylesheet | Operable global baseline, stable gutters and forced-colors fallback |
| Memory CRUD | Not implemented | Future memory service/panels | No live affordance without server capability |

No table-selection, upload, date-picker, account, or payment capability is needed in Phase 0.

### Primitive audit map

| Capability | Canonical owner | Source of truth | Allowed variants | Verification |
| --- | --- | --- | --- | --- |
| Form | `web/src/App.tsx` | Server max_message_chars; useConversation admission | Auto-growing textarea; native preferences radios | App interaction tests, IME and browser keyboard checks |
| Scrollbar | `web/src/styles.css` | Shared CSS scrollbar properties | Message pane and dialog body, forced-colors system fallback | Desktop/mobile scroll and Jump to latest browser checks |
| Select/Listbox | Native select in `web/src/spending/SpendingSheet.tsx` | Usage API exact-match filters | Character, work type, and model | Scope/filter interaction tests and browser keyboard checks |

## Conversation rules

- Initial load reads `/api/state` and `/api/health`; only current-session messages are restored. A reconnect may re-read state, but must not POST the previous message automatically.
- Composer remains usable during a reply. Enter sends; Shift+Enter inserts a line break; IME composition cannot submit.
- Stop is a separate action from Send. New input supersedes the active reply. Disable duplicate admission of the same draft during the immediate submission handoff without blocking genuinely new input.
- Preserve the real event types: accepted, thought_delta, thought_done, bubble_start, text_delta, reaction, care_notice, completed, stopped, error. Do not replace them with a generic text-only stream.
- A `care_notice` is an app card, never a character bubble: show it below its reply (`message_id`), in the app's voice, dismissible, never blocking the composer. Restore it from `/api/state.care_notices` after refresh. Contract: [docs/api/care.md](docs/api/care.md).
- Typing follows playback activity. Old players cannot change the new reply's typing state. Role/status changes and pending bubbles reserve enough space to avoid distracting jumps.
- The current backend stores generated/emitted text, not acknowledged rendered prefixes. Stop flushes already queued display events, then accepts the authoritative terminal state. Do not promise that stopping keeps only text visible before the click; prefix acknowledgements are later hardening.
- Preserve partial replies on ordinary failure; respect `discard` for provider-declined output. Offer reconnection/state reconciliation when delivery is uncertain. A deliberate resend must be clearly identified as a new send, because backend request deduplication is not available.
- An emoji-only response is a tapback with an accessible label, not an empty assistant bubble.
- Announce message completion and status changes politely; do not reannounce every token or the entire transcript.

## Asides and character changes

- Tap to see and Hidden are the two supported modes. “A little aside” is a proposed user-facing label for the fictional character cue. Explain this in Preferences; never market it as access to private reasoning.
- Hiding an aside does not remove stored text or change backend inference behavior. It changes display only.
- Reply language is an app-wide default shown first in Preferences. Build native radio choices from `/api/state.languages`, save `language` through the existing settings PATCH, and retain the confirmed selection on failure. Changing language preserves the current conversation and draft and applies from the next reply. Users can also request a switch in chat; this does not promise to persist a new app default. Saving uses a reserved status line and existing pending/error/success feedback.
- Persona PATCH now atomically cancels the active turn, ends the session, and changes character. Previous-tail context is scoped to that character. Same-persona/display patches preserve the session. Invalid combined patches make no partial change.
- The UI confirms switching from a populated conversation or draft, then rehydrates the authoritative empty session. Previous replies are never relabeled as the new character's.
- The selectable cast is Shin-chan, Chung Myung, Frieren and Maomao, with fresh persona IDs. An old or mismatched active session ends through normal retention before restoring or sending under the fallback persona. Old transcripts and spending records are not reassigned or deleted; legacy ledger labels remain readable.
- Earlier characters with recorded usage remain inspectable in Spending, marked Earlier character. This does not restore them to the chat picker. Last-chat timestamps are scoped to each persona, so a first meeting never borrows another character's greeting context.
- Character sheets own voice, pause motives, recall style and examples. Pauses are brief fictional cues, not a frequency quota or private model reasoning. Demo replies are character-specific canned examples; live voice quality requires a hosted model.

## Session and retention rules

- New conversation calls `/api/conversation/end`; it ends the session and clears the visible active thread. It does not instantly erase the old local transcript. Name this consequence in its explanatory sheet/dialog.
- Idle closure is server-owned after approximately 30 quiet minutes. Do not show a live expiry countdown from a browser timer.
- Ended transcripts are retained for roughly 3, 24, or 72 hours depending on depth, capped by server configuration. Current `/api/state` does not expose tier or `retain_until`; exact per-conversation claims need an API addition.
- No permanent archive rail in this release. A page refresh restores the active conversation, as supported by the backend.
- Retention details belong in Preferences. Disclose that hosted replies send prompt context to the configured provider; do not claim all processing stays on-device.

## Recovery, responsive layout, and accessibility

- Distinguish Demo replies (fake provider), service unreachable, live model, and interrupted stream. Never label canned demo mode as a connection failure.
- Settings, Stop, and New conversation receive pending/failure states. Preserve the old confirmed setting if a mutation fails. Keep the draft until a send is admitted or reconcile against server state on ambiguous failure.
- Chat position and draft survive opening panels. Do not persist drafts in localStorage. Reading upward suspends auto-follow and reveals Jump to latest.
- Desktop may use a character rail and one contextual drawer. Mobile uses one column with modal sheets. Keep the composer reachable with the virtual keyboard and safe-area insets.
- Use semantic controls, visible focus, WCAG AA contrast targets, touch-friendly targets, reduced motion, and a readable 16px message baseline. Do not rely on color or hover alone.
- Modal sheets/dialogs trap focus, isolate background content, support Escape, and restore trigger focus. Desktop also uses a modal sheet for consistent behavior; no nonmodal drawer is shipped.

## Cost transparency

- Every model call is recorded in one server-side ledger (`spend` table, `src/chatty/spending.py`) with kind, model, input/cache-write/cache-read/output tokens, and estimated USD. Replies record kind `reply`; background jobs must record their own kind through `Spending.record`, so totals always include them. The ledger stores no message text and outlives transcripts.
- Each reply's terminal event (`completed`, `stopped`, `error`) carries `cost` (that call) and `spending` (running totals: conversation, character, today, all time). `/api/state` returns per-message `cost` and current `spending`; `/api/spending` returns the conversation-focused report. The full call log, summaries and live feed are documented in [docs/api/usage.md](docs/api/usage.md).
- Costs are estimates at dated list prices, never presented as a bill. A stopped reply whose output was not reported shows "≥" (a lower bound). A model without a known price shows tokens only. Demo replies show "Demo · free". Never show an unknown cost as $0.
- Display is backend-owned (`cost_display`: `reply`, `total`, `off`). Hiding costs never stops recording them. A three-part ribbon shows conversation, current-character lifetime and app all-time totals; each opens the corresponding Spending scope. Per-reply stamps unfold a receipt below the reply.
- One `useUsage` subscription consumes `/api/usage/stream`, revalidates `/api/usage/summary` and the spending/session metadata from `/api/state`, and shares authoritative totals across UI surfaces. The state read never restores chat messages or drafts; session and persona IDs must match before scoped totals are used. Old GET responses cannot overwrite newer ones, and fewer recorded calls cannot replace a fresher total. Feed failures retain readable totals with a freshness notice; retry never posts a message.
- The sheet uses `/api/usage/calls` with server-side scope/work/model filters and cursor pagination. CSV export uses identical filters. Filters affect receipts, not the scope's headline total. Selecting another character here changes only the spending view.
- Inspecting older pages preserves them when live activity arrives and offers Refresh calls. Native disclosure rows expose outcomes, duration, models, token/cost parts, and incomplete usage. No prompt or reply text is searched or displayed by the ledger.
- New conversation and idle rollover reset only the conversation total; app and character history persist. Demo mode must not mask earlier paid history. Missing output usage or prices are never rendered as zero charges.

## Future memory surface

Ship lists before the graph: People, Topics, Episodes, and Threads, each with readable details. Show vivid/hazy/faint in text, not opacity alone. The graph is an alternative navigation view with a list equivalent and keyboard access.

Edit/pin/forget/disable, character canon, boundaries, and “Why this came up” depend on verified future APIs and provenance. Association strength is not calibrated factual confidence. Do not display fake explanations or infer memory use from response wording alone.

Search terms and memory text remain out of shareable URLs and analytics. Search clear is immediate and IME-safe. Future irreversible forgetting requires explicit scope/consequence, immediate cache invalidation, and no false Undo.
