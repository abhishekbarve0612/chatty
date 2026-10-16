# Chatty notebook frontend implementation plan

**Goal:** Integrate the approved notebook design into the existing React/Vite Phase 0 app.
**Spec:** `docs/superpowers/specs/2026-10-16-chatty-frontend-ux.md`, `UX-CONTRACT.md`, and `docs/design/2026-10-16-chatty/notebook/refined-A.png`.
**Execution:** Native in this chat, authorized by the user's explicit request to start building on 2026-10-16. Preserve the existing backend and pacing; make only integration changes needed for accurate frontend behavior.

## Global constraints

- React 18 and Vite; no replacement framework or production component library.
- Use the approved 12UI conversion as the visual/assets baseline. Remove unsupported attachment/presence controls and fabricated persona copy.
- Keep existing real SSE events, multi-bubble replies, reactions, optional asides, refresh persistence, and server retention policy.
- No browser persistence of transcript/drafts, fake durable memory features, new provider/model selection, or public deployment.
- Desktop and mobile, keyboard, IME, reduced motion, scroll position, safe-area composer, readable contrast, and explicit recovery states.
- Changes happen in the managed `codex/notebook-ui` worktree. Do not overwrite primary checkout changes or merge/push without authorization.

## Review focus

- Stop/new-message races and events from superseded reply players.
- Persona changes during a reply and previous conversation context crossing persona identities.
- Settings/network failures preserving the confirmed preference, draft, and visible conversation.
- Partial stream or protocol failure showing a recoverable state without an automatic duplicate POST.
- Narrow keyboard/drawer layout and reading upward while replies arrive.

### Task 1: Accurate integration contracts

Files: `src/chatty/conversation.py`, `src/chatty/store.py`, `web/src/api.ts`, `web/src/chat.ts`, `tests/test_conversation.py`, `web/src/chat.test.ts`.

- [x] Add failing tests for atomic persona switch ending current session, same-persona settings preserving session, invalid combined patches making no partial change, and previous tail scoped by persona.
- [x] Add failing client tests for preserved timestamps/message IDs, declined thoughts discarded, CRLF framing split between network chunks, and stream EOF before a terminal event.
- [x] Implement those contracts; expose configured message maximum and retention/session-gap information in state. Keep the state extension backward compatible for existing fields.
- [x] Run full backend and client suites and typecheck. Expected: all pass; no real model required.
- [x] Commit integration contracts and record evidence in the ledger.

### Task 2: Notebook visual system and reusable controls

Files: `web/src/styles.css`, `web/src/ui/*`, `web/src/characters.ts`, `web/public/assets/*`, `DESIGN.md`.

- [x] Inspect the completed 12UI HTML, LayerDoc, and assets; retain approved portraits and paper treatment as local assets, with no screenshot used as UI.
- [x] Implement semantic icons, avatar, buttons, notices, and accessible dialog/panel primitives. Use native dialog with modal focus management and Escape; preserve focus on close.
- [x] Adopt shared visual tokens in CSS and update DESIGN.md in the same change. Keep paper edges subtle, ordinary body text readable, and responsive layouts independent of fixed image dimensions.
- [x] Add meaningful component checks for dialog keyboard/focus behavior and actionable notices; visual-only CSS is verified in browser.
- [x] Run targeted tests/typecheck/build and commit visual system.

### Task 3: Reliable conversation state and playback

Files: `web/src/useConversation.ts`, `web/src/player.ts`, `web/src/useConversation.test.tsx`.

- [x] Add failing interaction tests for restoring actual server state, send admission/draft recovery, stop preserving queued text, newer turn owning typing state, settings rollback, and new-conversation failure retaining messages.
- [x] Extract conversation state from App, guard obsolete turn callbacks, serialize immediate send admission, and preserve draft on rejected/ambiguous sends. Reconnect with GET state, never silent POST replay.
- [x] Keep one pacing owner; support hidden-aside behavior and reduced-motion playback without changing stream meaning. Clean up active streams/tasks on unmount.
- [x] Run client suite and typecheck; commit conversation state.

### Task 4: Integrated notebook screens

Files: `web/src/App.tsx`, `web/src/conversation/*`, `web/src/preferences/*`, `web/src/App.test.tsx`.

- [x] Add failing tests for Send/Stop, IME-safe keyboard entry, aside disclosure, reaction-only response, persona-switch confirmation, settings failure, new-conversation confirmation, and preferences preserving draft.
- [x] Build rail/header, note-like message groups, margin aside, sticker tapbacks, empty/loading/errors, auto-growing composer, and Jump to latest using Task 3 state and Task 2 controls.
- [x] Integrate real preset selection, tap/hidden preferences, truthful demo/model status, and server-backed retention explanation. Omit memory controls until supported; explain forthcoming memory only in preferences.
- [x] Implement narrow rail replacement, safe-area spacing, focus visibility, reduced motion, and polite completion announcements without per-token rereads.
- [x] Run full client suite/typecheck/build; commit integrated UI.

### Task 5: Browser validation and design alignment

Files: runtime CSS/components as needed; screenshots and QA artifacts outside committed source.

- [x] Run a fresh fake-provider backend with temporary data, build and serve the real client, and inspect desktop plus mobile in the in-app browser.
- [x] Exercise casual replies, multi-bubble pacing, asides tap/hidden, reactions, Stop, superseding messages, refresh, character switch, preferences failures/reconnect, keyboard, and manual scrolling.
- [x] Run target-based 12UI Improve against the approved LayerDoc/image. Apply safe recommendations, preserve required functionality, and record intentional changes from placeholder source controls.
- [x] Fix observed behavior bugs with regression tests; rerun affected checks and the full required suites once final changes settle.
- [x] Commit fixes and update README with how to run/test the implemented UI.

### Task 6: Final review and delivery

- [x] Run backend tests/lint, client tests/typecheck/build, design-document lint, and static UI audit; distinguish static evidence from actual browser checks.
- [x] Obtain one fresh-context whole-change review, resolve material findings with regression tests, and record remaining limitations.
- [x] Preserve approved references, verify branch and working state, and open the working local app for the user with desktop/mobile screenshot evidence.
- [x] Deliver the tested branch/worktree without publishing, pushing, or merging it into shared main automatically.
