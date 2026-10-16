# Chatty frontend UX design

Date: 2026-10-16
Status: user approved refined A's shared-notebook/paper-note direction on 2026-10-16 (“Yes, looks great.”). Shared-notebook refinement and sibling-state exploration are complete. Application implementation has not started in this UI task.
Baseline: clean `main` at `26dcec9`.

## 1. Design brief

Make the existing app pleasant and reliable enough to test the core feeling of texting a fictional character. Give the entire planned product a coherent home, while shipping only controls supported by the current backend.

The updated accepted review overrides the older spec and implementation order. It adds depth-based temporary transcripts, personality-dependent hesitation, a sleep/consolidation loop, associative memory, people, canon, relationship state, and later memory controls. UI design must accommodate these additions without presenting them as built today.

Use the existing React/Vite frontend and Python APIs. This task does not select a new model, alter the speaker prompt, or change retention policy.

## 2. Selected experience: a shared notebook

The user selected candidate A's calm sidebar, soft green palette, portrait identity, and generous whitespace, and explicitly asked for visual and interaction personality beyond ordinary chat. Strict minimalism is a preference, not a hard constraint. The main screen should feel like a shared notebook: a small place to return to, with notes passed across a page. Character identity is clear, conversation fills most of the screen, and the familiar composer stays within easy reach.

Distinctive signature: a small folded aside peeking from the margin of its assistant note, optionally opened by the user. Short utterance groups use restrained paper-slip shapes and ink-like accents rather than identical pill bubbles. Reactions attach to the user's note like small stickers. Future memory belongs in a contextual “Their mind” drawer that can show what is vivid, hazy, or faint. Avoid decorative brain diagrams, relationship meters, fake human online status, and performance dashboards in the conversation.

Keep the metaphor subordinate to usability: chronological order, clear sender ownership, ordinary Send/Stop controls, readable type, keyboard access, and obvious disclosure labels. No page-turn gestures, draggable notes required for navigation, handwriting body text, or decorative paper assets behind messages. Personality colors can follow the chosen character; do not infer mood from timing or pretend the backend supplies mood data.

| Distinctive mechanic | Existing foundation | User value |
| --- | --- | --- |
| Passed notes / short utterance groups | Real multi-bubble reply events | Conversation feels spontaneous without adding extra delays |
| Margin aside | Actual thought events, tap/hidden preference | Optional expressive moment without interrupting reading |
| Sticker tapback | Reaction event attached to user turn | Acknowledgement can be a small gesture rather than another text |
| Character bookmarks | Three actual persona presets | Easy access and visible personality, without an inbox full of fake history |
| Memory keepsakes | Future gist/detail, strength, origin, episode APIs | A trustworthy place to inspect remembered meaning |
| Gentle return context | Actual timestamps and active session state | Familiarity without fabricated automated greetings |

Low-contrast fade belongs to decorative edges only. Readable memory content remains accessible; vivid/hazy/faint are explicit labels. The frontend must never visually erase unread conversation on a timer or change server retention to support the metaphor.

Desktop concept:

```text
┌───────────────────────────────────────────────────────────────┐
│ Chatty       Mira · warm, easygoing         Preferences  More  │
├─────────────┬───────────────────────────────────┬─────────────┤
│ Characters  │                                   │ Contextual  │
│ Mira        │       a few short chat bubbles    │ drawer     │
│ Jules       │                 user text  [🌙]    │ (closed    │
│ Sam         │       [A little aside ▸]          │ by default)│
│             │                                   │             │
│ New         │       [Jump to latest]            │ Their mind │
│ conversation│       Message Mira… [Stop] [Send]  │ later      │
└─────────────┴───────────────────────────────────┴─────────────┘
```

The rail is optional below wide-desktop widths. At phone widths use one conversation column with a compact identity header and sheets for character selection/preferences. Do not squeeze three columns onto a narrow screen.

## 3. Current capabilities and integration

| UI mechanic | Actual backend/client support | Design consequence |
| --- | --- | --- |
| Restore active conversation | GET `/api/state` | Preserve refresh behavior; loading and reconnect states |
| Provider status | GET `/api/health` | Demo replies / model connection status; no fabricated presence |
| Send and pace reply | POST `/api/turns`, real SSE events | Reuse parser/reducer/player rather than recreating the stream |
| Several reply bubbles | bubble_start + text_delta | Group bubbles by reply without adding a second pacing system |
| Character aside | thought_delta / thought_done | Small optional disclosure; display mode tap/hidden |
| Emoji reaction | reaction | Attach to the user bubble; no empty assistant card |
| Interrupt | new POST or POST `/api/turns/{id}/stop` | Separate Stop and Send; reconcile queued playback |
| Character/display choice | PATCH `/api/settings` | Pending, confirmed, and failed states; character switch needs semantics resolution |
| End current conversation | POST `/api/conversation/end` | New conversation is not immediate deletion |
| Depth-based retention | Python store/retention logic | Explain general policy; exact deadline not exposed |
| Seeded “on my mind” | Server reads local JSON; no read API | Do not pretend the browser can inspect or edit it |
| Memory map/CRUD/canon/mood | Planned, no current endpoint | Design later screens; omit live controls until ready |

Preserve existing `api.ts`, `chat.ts`, and `player.ts` as behavioral owners. Split App into conversation shell, message group, composer, character picker, preferences, and shared feedback/overlay primitives. Add hooks for session state, turn lifecycle, and respectful auto-scroll.

## 4. Phase 0 screens and states

### Conversation

- Character name, short descriptor, and a compact service indicator.
- Comfortable message measure, clear ownership, grouped short reply bubbles, small timestamps only when useful. Store timestamps already exist, but current ChatItem drops them; preserve them in the next renderer.
- First visit: one short invitation to say something. No wall of suggested prompts or fake greeting messages.
- Returning visit: restore actual active messages. No made-up “I missed you” or automated opening added by the UI.
- Typing, optional aside, text streaming, inter-bubble pauses, reaction-only reply, stopped, and error states.
- Auto-growing text composer with Enter/Shift+Enter hints, IME safety, max-length feedback from the configured backend limit, and draft preservation.
- Jump to latest when reading above the bottom. A panel opening must not reset the conversation scroll.

### Character picker

Three compact cards/radios: Mira, Jules, Sam, with their actual taglines. Give them distinct restrained identity marks, not invented mood or personal activity. On small screens this opens from the character header.

Recommended behavior: choose a character and begin a new conversation with that character. Current backend PATCH alone cannot safely implement independent character conversations; see section 6. For the first frontend-only pass, label the existing option as a voice change if those backend changes are deferred.

### Preferences

- “Character asides”: Tap to see / Hidden. Explain that these are fictional character cues, separate from private model reasoning.
- “Conversation history”: plain explanation of temporary local retention and refresh behavior; no per-session countdown until supported.
- “Connection”: demo versus hosted model; technical model name can sit in a collapsed test-details section rather than the chat header.
- No API-key field, unsupported RAM-only mode, made-up memory disable switch, or fake retention editor.

### New conversation

A small explanatory confirmation when the current conversation contains messages: “Start a new conversation? This ends the current conversation. Its local transcript may remain until its retention window ends.” Buttons: Keep talking / Start new conversation. This is a distinct session boundary with consequences, not a permanent-delete warning.

Preserve the draft if cancelled. While pending, prevent duplicate submissions and keep geometry stable. On failure, retain the current conversation and explain recovery inline.

## 5. Overall app as memory phases arrive

| Surface | Contents | When usable |
| --- | --- | --- |
| Conversation | Current chat, asides, reactions, optional relevant memory callback | Phase 0 now; callbacks improve with recall |
| Their mind: list | Topics, people, episodes; gist and available detail | After memory read API exists |
| Their mind: graph | Alternative connected navigation; size/labels for strength, explicit vividness | After the list and graph data are trustworthy |
| Threads | Upcoming / ready / resolved; no invented outcomes | After thread lifecycle API |
| Character | Base persona; separate canon view of established fictional self-facts | After canon API; base presets available now |
| Boundaries and memory controls | Edit, pin, forget, disable, never bring up | After transactional control APIs |
| Why this came up | Actual contributing memory/canon references | After response provenance is supplied |
| Mood/life beats | Optional plain-language state/context, without scores | Later phases only; never inferred from frontend timing |

The future memory view should start as a clear list grouped by People, Topics, Episodes, and Threads. Selecting a node opens gist/detail in the same drawer, with origin and time when known. Shared episodes remain one record reachable through multiple topics. The graph must not replace readable lists or require dragging to use.

Show “Vivid,” “Hazy,” and “Faint” as explicit labels. Do not equate recall strength with factual certainty. Boundaries and pinned items need independent treatment because they do not decay. Do not expose closeness as a gameable score or reward streak.

## 6. Integration gaps and product decisions

1. **Character ownership:** current settings can change persona during a session, while existing messages lack a per-message persona ID. Recommended small backend addition: an atomic switch that stops the active reply, ends the session, applies the persona, and scopes previous-tail selection to the same persona. Otherwise use honest “Change voice” wording and avoid claiming separate character histories.
2. **Retention metadata:** exact tier/deadline requires state fields from the server. Until then, show the approved general policy only. Never reconstruct depth from browser message count.
3. **Interruption consistency:** current player flushes queued events so displayed text agrees with what the server stored. Keep that behavior; rendered-prefix acknowledgements are not built. Add a turn guard so old players cannot update the new turn's typing indicator or controls.
4. **Failure recovery:** current settings/new-conversation handlers have no visible error recovery, and stream failures offer no deliberate reconciliation UI. Add these in the frontend integration pass.
5. **Auto-scroll:** current effect always calls scrollIntoView. Replace with near-bottom tracking and an explicit return-to-latest control.
6. **Message grouping metadata:** ChatItem discards timestamps and uses local keys. Preserve server IDs/timestamps during hydration for reliable display and reconciliation.
7. **Capabilities:** future panels need real endpoints; a small optional server capabilities response can replace hardcoded phase flags when memory work lands. Do not guess capability from an empty list or hide a failed API as “not built.”
8. **Input limits:** the server's message maximum is configurable, currently 8,000 characters by default, but is not returned by state/health. Expose the real limit before showing a precise counter; otherwise handle the server's size error without claiming a fixed client-side maximum.

These gaps are not authorization to redesign backend memory architecture. Most UI improvements can ship independently; character switching and exact retention need small, explicit contracts.

## 7. Visual exploration and selection

12UI generated four alternative conversation-screen concepts from the same synthetic brief. The user selected A and requested stronger personality. A Branch run expanded it into four sibling states: main conversation, expanded aside, preferences/character panel, and an explicitly labelled future memory view. A final two-candidate redesign changed the main conversation composition. Refined A is the recommended conversation direction; the Branch images remain exploratory references for companion states. The brief excludes fabricated live memory, human presence, read receipts, decorative stock photos, and unsupported upload actions.

Use refined A as the approved conversation source and original A/Branch states as supporting references. Do not mix unrelated palettes from several candidates or rebuild a selected image from memory. The visual review is complete; preserve the documented placeholder corrections when exporting/integrating. Narrow-layout behavior remains part of the written contract and needs its own implementation/browser validation.

The first Branch expansion was visually consistent but insufficiently distinctive and included unsupported affordances. The two-candidate style-preserving redesign establishes a stronger conversation-notebook composition: a margin line, clean entries/paper slips, and an aside tab attached to its entry. Actual generated images were reviewed against the behavior contract; model-added controls and copy do not become product decisions. Required corrections are recorded with the images: remove uploads/presence/read receipts and duplicated controls; restore actual persona copy and truthful service status. Do not create another round of paid concepts merely to remove obvious placeholder affordances.

Record the actual candidate images and selection in `docs/design/2026-10-16-chatty/README.md`. Once selected, update DESIGN.md and runtime tokens together during implementation. The current DESIGN.md is an observed baseline, not approval of the old styling.

## 8. Implementation sequence after design selection

1. Preserve the current parser/reducer/player and record current API contracts in targeted tests.
2. Establish shared tokens, buttons, feedback, and accessible drawer/dialog primitives from the selected design.
3. Build conversation shell/message groups/composer with real stream states, respectful scroll, draft recovery, and interruption guards.
4. Integrate character selection, asides preferences, New conversation, and truthful service/retention information.
5. Validate fake-provider flows, Unicode/IME, reaction-only replies, interruptions, refresh, server failure, narrow screens, keyboard, and reduced motion. Hosted-model testing uses configured credentials separately.
6. Extend the same shell to memory lists and later graph controls only when those APIs exist.

The existing Python module and accepted phased plan remain the backend source of truth. This frontend work should not restart the original twelve-task backend plan.
