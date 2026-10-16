# Notebook implementation and verification

Implemented on `codex/notebook-ui` from `main` at `26dcec9`, retaining React 18 and the Python Phase 0 backend. The approved refined A image remains the visual reference.

## Working mechanics

Real streamed multi-note replies, queued playback and separate Stop, sticker reactions, optional folded asides, persona changes with session isolation, server-backed preferences, new-conversation confirmation, refresh restoration, admission-safe sends, and explicit reconnection. Drafts survive rejected sends and failed mutations. No durable memory controls or attachment placeholders are simulated.

Desktop uses the character rail; phones use native character/preferences sheets. Native modal behavior provides Escape, focus containment, background isolation, and trigger restoration. Reading upward reveals Jump to latest. A ResizeObserver preserves bottom following when the viewport changes, while manual reading stays in place.

## Verification on 2026-10-16

- Backend: 42 tests; Ruff clean.
- Frontend: 21 tests covering the real fetch/SSE boundary, IME, draft preservation, failures, interruption, superseded replies, emoji limits, idle expiry, and reconnect races.
- Production typecheck/build passed; approximately 54 KB compressed JavaScript plus a locally bundled font.
- Dependency audit: zero reported vulnerabilities.
- DESIGN.md lint: zero errors/warnings. Static UI audit explicitly includes `web/src`, with zero findings; this does not replace browser evidence.
- In-app browser: desktop 1280×720 and 1536×1024; phone 390×844 and shortened 390×480. Verified streamed split replies, aside disclosure, tap/hidden persistence, Stop with preserved partial content, reaction-only replies, character confirmation/switching, refresh restoration, Escape/focus/draft preservation, manual scrolling/Jump to latest, and no horizontal overflow. No application console warnings/errors observed.
- One independent read-only review identified three P2 recovery defects. Each was reproduced with a failing regression test and fixed. Focused follow-up confirmed all three resolved, with no remaining material issue in the fixes.

## Design alignment

12UI conversion `f4e125cf-49ee-4ff3-9d68-acddfe73e417` and responsive export `99180fb3-1d2c-42d1-9c28-ebd544ad01f2` supplied portraits and paper assets. Optimized assets are local WebP files; the background is cropped to remove mockup controls and borders.

Target-based Improve reused the existing LayerDoc twice, with no additional purchase. The final kit is `/tmp/chatty-ui-alignment-final`. Automated selector overlap was only 30%, below its 60% threshold, so it is not a pixel-fidelity pass. Direct screenshot comparison guided safe rail typography, margin, conversation width, and composer alignment. Broad generated edits were rejected because they changed identities, converted real buttons into static text, or removed semantic layout.

Intentional differences from the concept: truthful persona descriptions, branding/empty state, genuine date and demo status, one Preferences action in the rail plus a mobile/header entry, no attachment action, Stop only while replying, and a stable action slot. The margin and notes grow with real content rather than fixed screenshot coordinates.

## Practical limits

Browser QA used an isolated local fake provider and temporary SQLite data, with no hosted credentials or production data. Hosted model quality was not tested. Virtual keyboard behavior was approximated with viewport changes; physical iOS/Android testing and screen-reader testing remain useful before release. Long-term recursive memory is future backend work.

The running preview is `http://127.0.0.1:8123`. Screenshot evidence is outside source in the task's visualization directory (`chatty-desktop.jpg`, `chatty-mobile.jpg`). No push, public deployment, or merge into main was performed.
