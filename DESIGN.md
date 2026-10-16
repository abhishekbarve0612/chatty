---
version: alpha
name: Chatty
description: Current Phase 0 visual baseline with an approved shared-notebook redesign direction.
colors:
  background: "#f6f4f0"
  surface: "#ffffff"
  text: "#1f1d1a"
  muted: "#6f6a62"
  line: "#e4dfd6"
  primary: "#2f6f5e"
  on-primary: "#ffffff"
  danger: "#b0413e"
typography:
  body:
    fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif'
  utility:
    fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif'
rounded:
  control: "8px"
  composer: "12px"
  bubble: "16px"
  bubble-tail: "4px"
spacing:
  content-padding: "16px"
  control-gap: "8px"
  chat-max: "720px"
components:
  button:
    rounded: "{rounded.control}"
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
  bubble:
    rounded: "{rounded.bubble}"
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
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
---

# Chatty design context

## Overview

This file records the observed Phase 0 implementation on `main` at `26dcec9`. It does not approve a new palette or claim the current UI passes accessibility checks. The proposed redesign lives in [the frontend UX design](docs/superpowers/specs/2026-10-16-chatty-frontend-ux.md).

User-selected direction, 2026-10-16: candidate A, expanded toward a shared-notebook experience with margin asides, note-like utterance groups, and sticker tapbacks. The user allows more color and expression than a strict minimal interface, while requiring easy navigation and obvious mechanics. Runtime values below remain the current baseline until the selected design is implemented; the source images are in [the visual directions](docs/design/2026-10-16-chatty/README.md).

The user approved the refined A paper-note treatment on 2026-10-16 (“Yes, looks great.”). Preserve that direction rather than starting another visual exploration. Keep the documented corrections to placeholder controls/copy. Visual approval does not make the future memory surface an implemented capability or change backend retention policy.

Audience: a person dropping in for relaxed conversation with a fictional AI character. Product register: a personal messaging tool. English controls are the current baseline; messages must safely display Unicode and support IME composition. No Japan-specific market is established.

The creative direction is an intimate texting space with short conversational bursts and optional character asides. The distinctive memory surface belongs beside the conversation and should arrive when its backend is ready. Avoid productivity dashboards, companion relationship scores, fabricated online presence, and permanent history-navigation patterns that contradict fading transcripts.

Canonical token ownership remains **Model B: runtime CSS owns values**. `web/src/styles.css` → CSS custom properties → current App/Message controls; this document mirrors the observed light palette. A selected redesign must update the runtime owner and this file together. Do not treat image-generated colors as approved runtime tokens yet.

## Colors

The light palette uses the exact frontmatter values. Mapping: background → `--bg`; surface → `--surface`; text → `--text`; muted → `--muted`; line → `--line`; primary → `--accent` and current `--me`; on-primary → `--me-text`; danger → `--danger`. Assistant bubbles use `--them`, currently white in light mode.

Current automatic dark overrides: `--bg: #161514`, `--surface: #1f1e1c`, `--text: #ece8e1`, `--muted: #9b958b`, `--line: #2f2d2a`, `--me: #3f8a76`, `--them: #262522`, `--accent: #5fb09a`, `--danger: #e07a76`. These are baseline evidence, not a verified contrast contract. In particular, white text on light green actions needs checking before retaining the dark palette.

Status must always have text or an icon label as well as color. “Demo replies” describes fake-provider mode; it must not be styled or announced as a network outage.

## Typography

The current single system stack serves both body and utility roles. Messages use 1.4 line height; smaller labels range from 0.75rem to 0.9rem. The redesign should establish clearer role hierarchy without making everyday conversation look like editorial content. Keep body text at a comfortable 16px baseline and test long words, emoji, and mixed scripts.

Retain plain sentence-case control labels. Aside text may be visually quieter, but must remain readable and must not be described as private analytic reasoning.

## Layout

Current layout is one 720px-wide column with a wrapping header, internally scrolling messages, and a bottom composer. The proposed shell may add a compact character rail on wide screens and a contextual drawer, while keeping the conversation measure near this width.

Chat owns its vertical scroll. Opening a drawer must preserve chat position and draft. On narrow screens, drawers become accessible sheets; the composer must remain above the virtual keyboard and safe area. Do not force scroll to the latest message when the user is reading earlier content.

## Elevation & Depth

The baseline relies on borders and surface color rather than shadows. Keep ordinary message surfaces quiet. Reserve elevation for overlays. No decorative glass panels, animated background particles, or ambient effects that compete with the message text.

## Shapes

Current controls use 8px radius, composer 12px, bubbles 16px with a 4px directional corner. These values are evidence from CSS. Tapbacks are small rounded attachments to the user bubble, with spacing that prevents overlap with following content.

## Components

### Current owners

- Conversation, composer, persona selection, loading/errors: `web/src/App.tsx`.
- Stored-message hydration and reply reduction: `web/src/chat.ts`.
- Pacing and stop-time flush: `web/src/player.ts`.
- HTTP and SSE contracts: `web/src/api.ts`.
- All runtime visual tokens: `web/src/styles.css`.

There are no shared button, drawer, dialog, toast, or field primitives yet. Their proposed owners are recorded in [UX-CONTRACT.md](UX-CONTRACT.md); they must be introduced through the implementation task that needs them.

### States and motion

Preserve short multiple bubbles, emoji reactions, explicit Stop, and optional tap-to-expand asides. Use subtle typing feedback that indicates reply activity without claiming a person is online. Respect reduced motion and use stable-height indicators. The existing 650ms aside beat and capped inter-bubble delays belong to the pacing module; avoid adding CSS delays on top.

### Content

Use “New conversation” for ending the current session; it is not immediate deletion. Use “Preferences” for display/privacy information and “Characters” for choosing a persona. Memory verbs later: “Edit memory,” “Pin,” “Forget,” “Resolve,” and “Don't bring this up.” Do not show those actions as working until the backend supports them.

## Do's and Don'ts

- Do make the conversation the dominant surface and keep controls secondary.
- Do preserve the temporary-transcript policy approved in the newer review document.
- Do distinguish a deliberate character aside from internal model reasoning.
- Do introduce one coherent shared visual system after a concept is selected.
- Don't invent stored memories, precise deletion deadlines, mood, or closeness data.
- Don't change backend retention or model behavior through a cosmetic UI decision.
- Don't persist message content or drafts in browser storage for convenience.
