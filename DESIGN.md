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
- `web/src/spending/`: price stamp and receipt slip, header tally, Spending sheet (hero total, tiles, per-reply bars, breakdown tables).
- `web/src/ui/`: Button, Avatar, Dialog, InlineNotice, Icon primitives.
- `web/src/chat.ts`, `player.ts`, `api.ts`: reduction, one pacing owner, HTTP/SSE contracts.

## Content and scope

Mira is warm/easygoing, Jules has dry wit, and Sam is thoughtful/candid. Changing character atomically ends the current session and scopes previous-tail context to that character. Confirmation explains draft clearing and temporary retention. New conversation ends a session; it does not immediately delete a transcript.

Preferences reads session/retention configuration from the server. Hosted replies send context to their configured provider. No drafts or transcripts use browser storage. Durable memory CRUD, graph navigation, provenance, uploads, accounts, and provider selection remain future backend work and have no simulated controls.

## Verification

Use [UX-CONTRACT.md](UX-CONTRACT.md) for behavior, interaction tests for failures and races, and rendered browser checks for layout/focus/scroll. Target-based 12UI alignment reuses the approved LayerDoc; apply safe geometry/style recommendations while preserving truthful copy and required controls. Low selector overlap is not evidence of pixel fidelity; compare screenshots directly.
