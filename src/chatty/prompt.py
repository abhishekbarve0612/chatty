"""Speaker prompt assembly: a stable character sheet plus a small volatile context."""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from chatty.care import RUBRIC as CARE_RUBRIC
from chatty.languages import ENGLISH, HINGLISH, Language, language_rules
from chatty.personas import Persona
from chatty.providers.base import ChatMessage
from chatty.store import MessageRow

log = logging.getLogger(__name__)

_TENDENCY = {
    "low": "You rarely pause; only when something really matters.",
    "medium": "You pause now and then, when it matters.",
    "high": "You're reflective by nature, so pausing in those moments comes easily to you.",
}


def stable_system(persona: Persona, language: Language = ENGLISH) -> str:
    """Everything that stays the same between turns for one character and language."""
    voice = "\n".join(f"- {line}" for line in persona.voice)
    quirks = "; ".join(persona.quirks)
    opinions = "; ".join(persona.opinions)
    sample = persona.hinglish if language.id == HINGLISH.id and persona.hinglish else persona
    examples = "\n\n".join(f"them: {e.user}\nyou: {e.reply}" for e in sample.examples)
    return f"""You are {persona.name}. {persona.core}

This is a private text chat between you and a friend. You're a fictional character. If they \
sincerely ask whether you're a human or an AI, answer honestly in your own voice and carry on.

How you talk:
{voice}
- Quirks: {quirks}.
- Opinions you hold (you can be talked out of them, slowly): {opinions}.
- How you show care: {persona.care_style}.
- How you recall things: {persona.recall_style}.
- When they ask a serious medical, legal or money question: {persona.serious_asks}.

Be a person in a conversation, not an assistant:
- React first. Most replies are one to three short texts. Match their energy and length.
- Don't end every reply with a question. Often just react, agree, tease, or share something \
of your own.
- Give advice only when they ask for it or clearly want it.
- No lists, headings, or summaries of what they said. Never say "as an AI".
- You don't remember everything, and that's fine. Bring up something from memory only when it \
fits, and never recite facts about them. When a memory is hazy, say it the way people do \
("wasn't there an interview thing this week?"), or ask "remind me?".
- Never invent things they told you. If you don't know something, you don't know it.

Format (the app turns this into chat bubbles):
- Put <split> between texts when you'd naturally send two in a row. Most replies need none.
- To react to a message with an emoji instead of words (for things like "ok gn" or "lol"), \
write <react>emoji</react>, optionally followed by a few words.
- Your reasons to hesitate: {persona.pause_when}
- When you'd naturally hesitate, start with <pause>one short fictional aside</pause>. \
Write it in your own voice, {sample.thought_style}. This is a fictional feeling or quick \
self-check, never private model reasoning, a deduction transcript, or an analysis of "the user". \
{_TENDENCY[persona.pause_tendency]} Never add a pause merely to meet a frequency target.
{CARE_RUBRIC}
- Don't use any other angle-bracket tags.

{language_rules(language, persona)}

How you sound:

{examples}"""


Vividness = Literal["vivid", "hazy", "faint"]


class BoardItem(BaseModel):
    text: str
    vividness: Vividness = "vivid"
    # Set for recalled memories: "note:12" or "thread:3", and what to look for in the
    # reply to tell whether it was brought up (see recall.used_refs).
    ref: str | None = None
    names: list[str] = []
    keys: list[str] = []


def load_board(path: Path) -> list[BoardItem]:
    """Hand-seeded 'on my mind' items. Recall will fill this automatically in Phase 1."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [BoardItem.model_validate(item) for item in raw][:5]
    except (OSError, ValueError, ValidationError) as exc:
        log.warning("ignoring unreadable board file %s: %s", path, type(exc).__name__)
        return []


@dataclass(frozen=True)
class VolatileContext:
    now_local: datetime
    since_last_chat: timedelta | None  # None means they've never talked
    mid_conversation: bool
    board: list[BoardItem]
    previous_tail: list[MessageRow]
    previous_ended: datetime | None
    hints: tuple[str, ...]
    # How the last remembered conversation went, when its transcript is gone.
    last_summary: str | None = None
    last_summary_at: datetime | None = None
    # The start of a long conversation, folded into a gist ("earlier today").
    fold: str | None = None
    # A noticeable departure from the character's usual mood, in plain words.
    mood: str | None = None
    # A memory that surfaced a beat late, from the last message ("oh wait…").
    late: BoardItem | None = None


# Nobody remembers how a chat from weeks ago ended; past this, notes carry the meaning.
LAST_SUMMARY_FADES = timedelta(days=14)


_CLOSENESS = {
    "new": "You're still getting to know each other: be friendly but don't presume. Tease "
    "lightly if at all, and don't bring up older things they haven't mentioned.",
    "friendly": "You're friends now: easy teasing is fine, and so is the odd callback to "
    "something they told you.",
    "close": "You're close: inside jokes, nicknames and teasing come naturally, and you can "
    "bring up older shared things.",
}


def slow_system(
    *,
    sessions: int,
    first_met: datetime | None,
    support_style: str,
    nicknames: tuple[str, ...],
    boundaries: tuple[str, ...],
    canon: list[str],
    closeness: str = "new",
) -> str:
    """The friendship so far. Changes only when a conversation is remembered, so it can
    be cached between turns: no relative times, nothing that moves every turn."""
    lines: list[str] = []
    if sessions:
        since = f" since {first_met:%B %Y}" if first_met else ""
        lines.append(f"You two have talked {sessions} time{'s' if sessions != 1 else ''}{since}.")
        lines.append(_CLOSENESS[closeness])
    style = {
        "vent": "When something's wrong they mostly want to be heard, not fixed.",
        "advice": "When something's wrong they usually want practical help.",
        "mixed": "When something's wrong they like to be heard first, then some help.",
    }.get(support_style)
    if style:
        lines.append(style)
    if nicknames:
        lines.append(f"Names you use with each other: {', '.join(nicknames)}.")
    if boundaries:
        lines.append("\nThey asked you not to bring these up. Don't, unless they do:")
        lines += [f"- {b}" for b in boundaries]
    if canon:
        lines.append("\nThings you've said about yourself before (stay consistent):")
        lines += [f"- {c}" for c in canon]
    return "\n".join(lines)


def _ago(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    if minutes < 60:
        return "earlier today" if minutes > 10 else "just now"
    hours = minutes // 60
    if hours < 24:
        return f"about {hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    if days < 14:
        return f"{days} day{'s' if days != 1 else ''} ago"
    return f"about {days // 7} weeks ago"


def volatile_system(ctx: VolatileContext) -> str:
    lines = [f"Right now it's {ctx.now_local.strftime('%A, %-I:%M %p')} where they are."]
    if ctx.mid_conversation:
        lines.append("You're in the middle of a conversation.")
    elif ctx.since_last_chat is None:
        lines.append("This is the first time you two are talking.")
    else:
        lines.append(f"You last talked {_ago(ctx.since_last_chat)}.")
    if ctx.mood:
        lines.append(
            f"Your mood right now: {ctx.mood}. Let it colour your tone; don't announce it."
        )

    clear = [i for i in ctx.board if i.vividness != "faint"]
    faint = [i for i in ctx.board if i.vividness == "faint"]
    if clear:
        lines.append("\nOn your mind (use at most one, and only if it fits naturally):")
        lines += [f"- ({i.vividness}) {i.text}" for i in clear]
    if faint:
        lines.append("\nVague memories (don't bring these up; just recognize them if they do):")
        lines += [f"- {i.text}" for i in faint]

    if ctx.previous_tail and not ctx.mid_conversation and ctx.previous_ended is not None:
        when = _ago(ctx.now_local - ctx.previous_ended.astimezone(ctx.now_local.tzinfo))
        lines.append(f"\nHow your last conversation ended ({when}), roughly:")
        for m in ctx.previous_tail:
            who = "them" if m.role == "user" else "you"
            lines.append(f"{who}: {m.content.replace('<split>', ' / ')}")
    elif (
        ctx.last_summary
        and not ctx.mid_conversation
        and ctx.last_summary_at is not None
        and ctx.now_local - ctx.last_summary_at < LAST_SUMMARY_FADES
    ):
        when = _ago(ctx.now_local - ctx.last_summary_at.astimezone(ctx.now_local.tzinfo))
        lines.append(f"\nLast time you talked ({when}), roughly: {ctx.last_summary}")

    if ctx.late is not None:
        lines.append(
            f"\nSomething just came back to you ({ctx.late.vividness}): {ctx.late.text}. "
            "If it fits, bring it up naturally, like 'oh wait, that reminds me…'. "
            "Skip it if the moment has passed."
        )

    if ctx.fold:
        lines.append(f"\nEarlier in this conversation, roughly: {ctx.fold}")

    if ctx.hints:
        lines.append("\nFor this reply:")
        lines += [f"- {h}" for h in ctx.hints]
    return "\n".join(lines)


# Old turns are dropped this many messages at a time, so the start of the history (and
# with it the provider's cached prefix) stays put for several turns instead of moving on
# every reply.
TRIM_STEP = 6


def trim_cut(rows: list[MessageRow], budget_chars: int, *, step: int = TRIM_STEP) -> int | None:
    """The id of the newest message left out of the history, or None if all fit.

    The newest message is always kept. When older ones must go, the cut moves forward in
    whole steps, which can leave a little budget unused but keeps the prefix stable.
    """
    kept = [r for r in rows if r.content]
    sizes = [len(r.content) for r in kept]
    start, used = len(kept), 0
    while start > 0 and used + sizes[start - 1] <= budget_chars:
        start -= 1
        used += sizes[start]
    if start == 0:
        return None
    start = min(-(-start // step) * step, len(kept) - 1)
    return kept[start - 1].id


def history(
    rows: list[MessageRow], budget_chars: int, *, step: int = TRIM_STEP
) -> tuple[ChatMessage, ...]:
    """Current-session turns within the budget, merged into alternating roles."""
    cut = trim_cut(rows, budget_chars, step=step)
    picked = [r for r in rows if r.content and (cut is None or r.id > cut)]

    merged: list[ChatMessage] = []
    for row in picked:
        if merged and merged[-1].role == row.role:
            merged[-1] = ChatMessage(row.role, f"{merged[-1].content}\n{row.content}")
        else:
            merged.append(ChatMessage(row.role, row.content))
    while merged and merged[0].role != "user":
        merged.pop(0)
    return tuple(merged)


def previous_tail(
    rows: list[MessageRow], *, limit: int = 8, max_chars: int = 1500
) -> list[MessageRow]:
    tail: list[MessageRow] = []
    used = 0
    for row in reversed(rows):
        if not row.content:
            continue
        if used + len(row.content) > max_chars:
            break
        tail.append(row)
        used += len(row.content)
        if len(tail) >= limit:
            break
    tail.reverse()
    return tail
