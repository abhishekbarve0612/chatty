---
version: alpha
name: Chatty
description: An ivory and sage shared notebook for fictional character conversations.
colors:
  background: "#f7f7f0"
  surface: "#fffefa"
  text: "#273126"
  muted: "#626c56"
  line: "#dfe4d6"
  primary: "#687d3d"
  on-primary: "#ffffff"
  selected: "#e7eddc"
  danger: "#9f4138"
typography:
  body:
    fontFamily: '"Roboto Variable", "Segoe UI", sans-serif'
  utility:
    fontFamily: '"Roboto Variable", "Segoe UI", sans-serif'
  ledger:
    fontFamily: 'Georgia, "Times New Roman", serif'
rounded:
  control: "12px"
  composer: "26px"
spacing:
  content-padding: "44px"
  control-gap: "10px"
  chat-max: "1140px"
components:
  button:
    rounded: "{rounded.control}"
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
  composer:
    rounded: "{rounded.composer}"
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
  caption:
    textColor: "{colors.muted}"
  divider:
    backgroundColor: "{colors.line}"
  inline-error:
    textColor: "{colors.danger}"
  selected-character:
    backgroundColor: "{colors.selected}"
---

# Chatty design context

## Direction

The user selected A and approved its refined shared-notebook treatment on 2026-10-16. Reference: [refined A](docs/design/2026-10-16-chatty/notebook/refined-A.png). Preserve ivory paper, sage notes, portraits, the quiet conversation margin, folded asides, and sticker reactions. Use real text and semantic controls over optimized local raster assets. The background uses a clean paper crop without baked-in controls or margin lines.

Chatty is for relaxed conversation with fictional AI characters. Avoid relationship scores, fabricated online presence, fake memory data, and permanent history navigation that contradicts fading transcripts. English controls are the baseline; messages support Unicode and IME composition. No Japan-specific market is established.

## Token ownership

Model B: `web/src/styles.css` owns runtime values; this document mirrors them. Background maps to `--paper`, surface to `--surface`, text to `--text`, muted to `--muted`, line to `--line`, primary to `--primary`, selected to `--selected`, and danger to `--danger`. Hover uses `--primary-hover: #52672e`. White action text is explicit in `.button-primary`; controls use `--radius-control`.

This release uses the approved light palette regardless of OS theme. Muted text and primary buttons use darker colors than the image for readability. State always has a text or icon label as well as color. Demo replies describes the fake provider, not a connection failure.

## Typography and shape

Self-hosted Roboto Variable, with system fallback; no external font request. Messages use 17px and 1.55 line height on wide screens, 16px on narrow screens. Notes wrap arbitrary text and preserve line breaks. The aside is a fictional character cue, never access to private model reasoning.

Messages use local paper backings and soft edges. Portraits appear once per reply group. Reaction stickers attach to the user note. Folded aside tabs disclose readable text inline. The composer has a quiet outlined surface, circular Send, and a separate stable Stop slot.

## Layout and behavior

Desktop has a compact character rail and internally scrolling conversation. At 760px and below, the rail becomes a character sheet opened from the header. Preferences uses a native modal right sheet on desktop and bottom sheet on mobile; the consistent modal implementation provides background isolation, Escape, keyboard containment, and trigger focus restoration. Confirmation dialogs can stack above it.

The conversation owns vertical scrolling. Reading upward suspends following and reveals Jump to latest. Opening a sheet preserves scroll and draft. The composer grows to 160px, stays outside the scrolling region, and includes dynamic viewport/safe-area spacing. Native keyboard behavior still warrants physical-device testing.

Controls have visible focus and 44px primary touch targets. Reduced motion removes visual animation and playback delays; hidden asides skip the aside beat. Polite completion announcements avoid per-token rereads. Forced colors removes decorative imagery and restores borders; scrollbars retain system fallback.

## Canonical components

- `web/src/useConversation.ts`: load, send admission, stream ownership, stop, settings, recovery.
- `web/src/App.tsx`: shell, composer, scroll following, sheets and confirmations.
- `web/src/conversation/Message.tsx`: grouped notes, timestamps, stickers, asides.
- `web/src/preferences/Preferences.tsx`: character actions, native display radios, retention/model disclosure.
- `web/src/spending/`: three-scope spending ribbon, reply receipts, live usage subscription, and a filtered/paginated call ledger in a native sheet.
- `web/src/ui/`: Button, Avatar, Dialog, InlineNotice, Icon primitives.
- `web/src/chat.ts`, `player.ts`, `api.ts`: reduction, one pacing owner, HTTP/SSE contracts.

## Content and scope

Spending uses the existing paper identity, a three-part scope selector, hairline ledger rows and a restrained serif total. `typography.ledger` maps to `--font-ledger` in the canonical stylesheet; all other spending type uses the existing Roboto. Feature geometry lives in `web/src/spending/spending.css`, imported by `styles.css`. Paper and the subtle footer sprig are optimized local assets from the selected 12UI D concept; portraits, icons, and branding retain their canonical owners.

The conversation ribbon shows This conversation, With the current character, and All time. A small last-reply label appears briefly after completion. It resets when a new page or character starts. A reply in progress has no invented running charge. Each price stamp unfolds a receipt. The sheet shows scoped totals, app-wide foreground/background spending, character totals, native work/model filters, CSV export, and older calls. Selecting a character in Spending inspects costs without switching the conversation.

Unknown costs remain unknown, partial totals show a lower bound, and demo mode cannot hide earlier paid ledger amounts. Amounts are estimates in USD. Background work refreshes via one shared usage feed; stale totals remain visible with a paused/refresh notice. The backend price table is authoritative and the UI contains no hardcoded model rates.

The cast is Shin-chan, Chung Myung, Frieren and Maomao. Shared `Avatar` uses local, generated gouache portraits on ivory; character fallback backgrounds use ochre, plum, lavender and jade tints in the canonical stylesheet. The notebook's global sage palette remains unchanged. Character descriptions come directly from the server. A failed portrait falls back to an initial and does not prevent loading the next character's portrait.

Pause motives differ: Shin-chan reacts first, Chung Myung steps back for consequences and loyalty, Frieren notices delayed emotional meaning, and Maomao considers evidence and trouble. Frequency is a soft ceiling, never a quota. Asides are short fictional cues. Each sheet has its own recall style, using only context actually supplied; this does not add a durable memory subsystem.

Changing character atomically ends the current session and scopes previous-tail context to that character. Confirmation explains draft clearing and temporary retention. An existing session belonging to a retired character ends through normal retention before the new default is displayed or sent a message. Retired costs keep their original attribution and remain in app totals. New conversation ends a session; it does not immediately delete a transcript.

Preferences reads session/retention configuration from the server. Hosted replies send context to their configured provider. No drafts or transcripts use browser storage. Durable memory CRUD, graph navigation, provenance, uploads, accounts, and provider selection remain future backend work and have no simulated controls.

Reply language appears first in Preferences, using the existing native radio choice cards. Names, descriptions and IDs come from the server's language list. The confirmed selection changes only after saving; saving reserves a small status line and disables settings controls. If disabling the fieldset blurs the radio, keyboard focus returns to it after saving without stealing focus from another control. This is a default for every character, applied from the next reply without clearing the conversation or draft. UI labels remain English.

## Verification

Use [UX-CONTRACT.md](UX-CONTRACT.md) for behavior, interaction tests for failures and races, and rendered browser checks for layout/focus/scroll. Target-based 12UI alignment reuses the approved LayerDoc; apply safe geometry/style recommendations while preserving truthful copy and required controls. Low selector overlap is not evidence of pixel fidelity; compare screenshots directly.
