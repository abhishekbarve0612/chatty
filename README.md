# Chatty

A conversational companion that feels like texting a friend rather than querying an assistant. It replies instantly, has its own personality, sometimes visibly hesitates before saying something delicate, and remembers the way people do: today's chat in detail, older ones only roughly.

This is a working prototype: the conversation, plus durable memory (Phase B of the [roadmap](docs/superpowers/plans/2026-10-17-chatty-memory-roadmap.md)). See [the review and proposals](docs/superpowers/specs/2026-10-16-chatty-review-and-proposals.md) for the overall design and [the Phase 0 plan](docs/superpowers/plans/2026-10-16-chatty-phase0.md) for what is built here.

## What works now

- **Streamed replies** that can arrive as several short chat bubbles, with typing pauses between them.
- **Emoji reactions.** "ok gn" can get a 🌙 on your message instead of a reply.
- **Folded character asides.** A fictional cue can appear as *A little aside*. Unfold it inline, or choose *Hidden* in Preferences. How often it pauses depends on the personality.
- **A shared notebook UI.** Portraits, paper notes, a conversation margin, and sticker reactions. Phone-sized screens use character and preference sheets. Reading older messages pauses auto-follow and offers *Jump to latest*.
- **Four fictional characters**, interpreted for casual chat with original dialogue:
  - Shin-chan: impulsive, imaginative; pauses for trouble, temptation, or genuine hurt.
  - Chung Myung: blunt and loyal; steps back for strategy and responsibility.
  - Frieren: quiet and curious; reflects when small details gain emotional meaning.
  - Maomao: practical and observant; hesitates when evidence or consequences matter.
- **Interruptions.** Sending a new message cuts off the current reply. Separate *Stop* flushes already received events and keeps the server's partial reply; generated text may briefly catch up with the screen.
- **Conversations that fade by depth.** A conversation ends after 30 quiet minutes. How long its transcript is kept afterwards depends on how deep it was: about 3 hours for a quick hello, 24 hours for a longer chat, up to 72 hours for a long heartfelt talk. Within that window, the next conversation knows roughly how the last one ended.
- **Survives refresh and restart.** The current conversation is stored locally in SQLite.
- **Time awareness.** The character knows the time of day for you and how long it has been since you last talked.
- **Spending you can follow.** Three live totals show this conversation, the current character's lifetime usage, and the whole app. Each reply has an expandable cost receipt. Open any total to inspect replies and background tasks, filter by work type or model, load older calls, or export the filtered ledger as CSV. Estimates distinguish missing usage from zero charges; demo mode preserves earlier paid history. The ledger stores usage metadata, never message text. See the [usage API](docs/api/usage.md).
- **English or Hinglish.** Pick the reply language app-wide. In Hinglish, characters text in Hindi and English mixed, in English letters, and lean back toward English when you write in English. See the [language API](docs/api/language.md).
- **Memory.** When a conversation ends, the character remembers what mattered: a few condensed notes, people, dated follow-ups ("how did the interview go?"), what it said about itself, and how you like to be supported. Before every reply, matching memories come back as vivid, hazy or faint, and the wording follows. Memory is per character, fades with age, and is refreshed when it comes up. Small talk costs no model call. Everything it remembers can be edited, pinned, deleted, exported or forgotten at once, and "forget that" or "don't bring up my dad" said in chat is applied when the conversation is remembered. See the [memory API](docs/api/memory.md).
- **Memory that behaves like memory.** Memories fade on a forgetting curve, last longer when they mattered, and come back stronger each time they come up. Old details blur a step at a time. The friendship grows from new to close, and that changes how familiar the character acts. After a long gap it says "it's been a while" (never a guilt trip). A light mood leans toward what you bring and settles back within hours.
- **Recall by meaning.** With the optional embeddings extra (`uv sync --extra embeddings`, a 67 MB local model, nothing sent anywhere), memories are also found by meaning: "finally got the lentils creamy" brings back "learning mom's dal makhani" a beat later, as "oh wait, that reminds me…". It's rare by design (at most once every six turns, and dropped if the moment has passed). Memories about the same person light each other up. Without the extra, recall is keyword-only.
- **Care notices.** When a message calls for real-world help, the app adds a quiet card below the reply, separate from the character: a "see a doctor" note for serious questions, support resources, or helplines for a crisis. Detection costs no extra model call, and a card doesn't repeat on every message. See [care notices](docs/api/care.md).
- **"On my mind" notes.** You can still seed extra notes by hand (see below).

## Run it

Requirements: Python 3.12+ with [uv](https://docs.astral.sh/uv/), and Node 20.19+, 22.12+, or a current supported release.

```bash
uv sync                              # add --extra embeddings for recall by meaning
npm --prefix web install
npm --prefix web run build          # the backend serves web/dist
cp .env.example .env                # then edit if you like
uv run python -m chatty             # http://127.0.0.1:8000
```

Without changes it runs in **offline mode**, with canned replies and no model, which is useful for UI work. To talk to Claude, set these in `.env`:

```bash
CHATTY_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...
```

`.env` is read from the directory you start the server in, so start it from the project root. Exported environment variables work too and take precedence over `.env`.

`CHATTY_MODEL` picks the speaker model; `CHATTY_MEMORY_MODEL` and `CHATTY_JUDGE_MODEL` optionally put background memory work and eval grading on other models. The default is `claude-opus-5-5` at low effort. `claude-haiku-5-5` is much cheaper and faster, and is worth comparing for chat. Server-side refusal fallback is on for models that support it (`CHATTY_FALLBACKS=false` turns it off).

Other providers work through one OpenAI-compatible adapter: name the model as `provider:model`, for example `CHATTY_PROVIDER=live` with `CHATTY_MODEL=ollama:qwen3:8b` for a free local model, or `openrouter:…`, `groq:…`, `gemini:…` and `openai:…` with that provider's key. Local and free-tier calls show as free; a provider that reports no usage shows an unknown cost, never $0. The speaker and memory models can also be switched at runtime through the [models API](docs/api/models.md). `CHATTY_MEMORY_BATCH=true` remembers conversations through Claude's Message Batches API at half price.

For frontend development with hot reload, run the backend as above and `npm --prefix web run dev` (it proxies `/api` to port 8000).

### Try the notebook

Send a longer message for a split reply, a message containing “anxious” for an aside, or “ok gn” for a sticker reaction. These examples work with the offline provider. Try Stop while a reply arrives, type a new message to interrupt, and refresh to restore the active session. Switching character opens a fresh session and asks before clearing a populated page or draft.

Enter sends, Shift+Enter adds a line, and IME composition does not send prematurely. Preferences saves the aside display setting on the server. Failed sends preserve the draft; Reconnect fetches saved state and never silently resends. Demo mode tests mechanics, not model quality. Long-term memory controls will arrive with their backend.

### Seeding "on my mind" notes

Copy `examples/on_my_mind.json` to `data/on_my_mind.json` and edit it. Each note has a vividness level, which controls how the character uses it:

- **vivid** notes can come up specifically.
- **hazy** notes come up loosely ("wasn't there an interview thing?").
- **faint** notes are never raised by the character, only recognized if you mention them.

Automatic memory now fills the board; hand-seeded notes are added after recalled ones.

## Privacy

Transcripts live only in `data/chatty.sqlite3` on your machine and are deleted when their retention window ends. Logs and diagnostics never contain message text. With the `anthropic` provider, each turn's prompt (character sheet, recent conversation, notes) is sent to Anthropic's API; the provider's own retention policy applies there.

## Develop

```bash
uv run pytest -q
uv run ruff check src tests
npm --prefix web test -- --run
npm --prefix web run typecheck
```

### Evals

`evals/scenarios/*.toml` are scripted conversations on a simulated clock ("three days later" takes no time), run through the real conversation code. Each step can check the assembled prompt, the reply, or ask a judge model to grade the reply against a rubric.

```bash
uv run python -m chatty.evals          # offline and free: prompt and reply checks only
uv run python -m chatty.evals --live   # the configured models; judge checks run; spends tokens
uv run python -m chatty.evals -k returns -v
```

`uv run python -m chatty.evals.recall_bench [--model …]` compares keyword and embedding recall on fixed cues and prints wrong-note and false-alarm counts per threshold (local, free).

A check marked `pending` describes behaviour that isn't built yet: it's reported, doesn't fail the run, and is flagged when it starts passing. `GET /api/diagnostics` shows the configured models and background job counts (metadata only).

## Layout

| Path | What it is |
| --- | --- |
| `src/chatty/models.py` | Which model serves each role; the model picker |
| `src/chatty/conversation.py` | Turn handling: one active reply, interruption, streaming events, session gaps |
| `src/chatty/migrations.py` | Versioned schema steps (`PRAGMA user_version`) |
| `src/chatty/jobs.py` | Persistent background jobs: retries, restart recovery, batch polling |
| `src/chatty/structured.py` | JSON model calls, validated, with one repair attempt |
| `src/chatty/memory.py` | Notes, people, threads, canon and relationship; vividness |
| `src/chatty/consolidation.py` | Turning a finished conversation into memory |
| `src/chatty/recall.py` | Choosing what's on the character's mind before each reply |
| `src/chatty/embeddings.py` | Local embeddings and note vectors (optional extra) |
| `src/chatty/late.py` | Late recall: "oh wait, that reminds me…" |
| `src/chatty/controls.py` | Memory controls: edit, pin, delete, boundaries, memory on/off, forget everything, export |
| `src/chatty/events.py` | The typed app event stream behind `/api/events` |
| `src/chatty/fold.py` | "Earlier today" gist for very long conversations |
| `src/chatty/care.py` | Care-notice levels, detection, cooldown and regional resources |
| `src/chatty/evals/` | Scenario runner and `python -m chatty.evals` |
| `src/chatty/prompt.py` | Stable (cached) character sheet plus volatile per-turn context |
| `src/chatty/markup.py` | Streaming parser for `<pause>`, `<split>`, and `<react>` |
| `src/chatty/rhythm.py` | Cheap per-turn hints: delicate moments, question streaks, closers, pause budget |
| `src/chatty/retention.py` | Depth-based transcript retention |
| `src/chatty/personas.py` | The four character sheets, pause motives and recall styles |
| `src/chatty/providers/` | Provider-neutral interface (streamed replies and JSON worker calls), Claude adapter (with batches), OpenAI-compatible adapter (Ollama, OpenRouter, Groq, Gemini, OpenAI), provider catalog, offline fake |
| `web/src/` | React client: SSE parsing, reply pacing, chat UI |
