"""Cheap per-turn heuristics (the "notice" loop). No model calls.

They produce soft hints for the speaker; the model still decides what to say.
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta

from chatty.personas import Persona

_WORD = re.compile(r"[\w']+")

# Moments where a person might hesitate before answering: emotional, awkward,
# tender, or puzzling. These only *invite* a pause; they never force one.
_DELICATE = re.compile(
    r"\b(died|passed away|funeral|grief|breakup|broke up|divorce|cancer|diagnos\w*|"
    r"hospital\w*|icu|surgery|accident|"
    r"fired|laid off|depress\w*|anxious|anxiety|panic|lonely|alone|crying|cried|"
    r"heartbroken|miss (him|her|them)|proud of|i love you|love you|propos\w*|pregnant|"
    r"confess\w*|embarrass\w*|awkward|weird question|dilemma|should i|ashamed|guilty|"
    r"jealous|scared|afraid|hurt|nobody|no one cares|"
    # Hinglish
    r"guzar ga(ya|yi|ye)|nahi rahe|dil toot\w*|akel(a|i|apan)|ro rah(a|i|e)|"
    r"rona aa\w*|dar lag\w*|sharam\w*|pyaar (ho|kart)\w*|naukri (chali|chhoot)\w*|"
    r"job (chali|chhoot)\w*|pareshan|udaas|bura lag\w*|dukh|kya karu+n|kya karoon|"
    r"koi nahi (hai|samajhta)|ajeeb sawaal)\b",
    re.IGNORECASE,
)

# Signals that need the careful path and plain, caring language.
_CRISIS = re.compile(
    r"\b(suicid\w*|kill myself|end it all|self[- ]harm|hurt myself|want to die|"
    r"don'?t want to (live|be here)|no reason to live|"
    # Hinglish
    r"marna chaht(a|i|e)|mar jaana chaht\w*|mar jaau+n|jeena nahi|jeene ka (mann|man) nahi|"
    r"zindagi khatam|sab khatam kar\w*|khud ko (khatam|nuksaan|hurt)\w*)\b",
    re.IGNORECASE,
)

# Asking the character to forget something or not bring it up. Applied at the next
# consolidation; in the moment the character just acknowledges it. Bare "forget it" is
# left out: it usually means "never mind".
_MEMORY_REQUEST = re.compile(
    r"\b(forget (that|this|about|what i (said|told)|i (said|told|mentioned)|everything)|"
    r"(don'?t|do not|never|stop) (bring(ing)? (that |this |it )?up|mention(ing)?|"
    r"remember (that|this))|please don'?t remind me|"
    # Hinglish
    r"bh?ool ja(o|na|iye)?|yaad mat (rakh|rakhna|dilana)\w*|"
    r"(mat|na) (bolna|puchna|poochna|yaad dilana)|mention mat|zikr mat|"
    r"(uske|iske|us|is) baare mein (baat )?mat)\b",
    re.IGNORECASE,
)

# Messages made only of these words read as a sign-off or a simple acknowledgement.
_CLOSER_WORDS = {
    "ok",
    "okay",
    "k",
    "kk",
    "lol",
    "lmao",
    "haha",
    "hahaha",
    "gn",
    "good",
    "night",
    "goodnight",
    "bye",
    "ttyl",
    "cya",
    "see",
    "ya",
    "you",
    "thanks",
    "thank",
    "ty",
    "nice",
    "cool",
    "same",
    "true",
    "fair",
    "mhm",
    "yep",
    "yeah",
    "nah",
    "sure",
    "alright",
    # Hinglish
    "acha",
    "accha",
    "achha",
    "theek",
    "thik",
    "hai",
    "haan",
    "han",
    "hmm",
    "chal",
    "chalo",
    "sahi",
    "shukriya",
    "thanku",
    "tc",
    "baad",
    "mein",
    "milte",
    "hain",
}


@dataclass(frozen=True)
class TurnSignals:
    delicate: bool
    crisis: bool
    hints: tuple[str, ...] = field(default_factory=tuple)
    closer: bool = False
    memory_request: bool = False


def word_count(text: str) -> int:
    return len(_WORD.findall(text))


def _ends_with_question(reply: str) -> bool:
    return reply.rstrip().rstrip("🙂😅😂🤔").rstrip().endswith("?")


def analyse_turn(
    message: str,
    recent_replies: list[str],
    recent_pause_flags: list[bool],
    persona: Persona,
) -> TurnSignals:
    """Build soft hints for the next reply.

    recent_replies and recent_pause_flags are the character's latest replies, oldest
    first, with thoughts removed and a flag for whether each one paused.
    """
    hints: list[str] = []
    crisis = bool(_CRISIS.search(message))
    delicate = crisis or bool(_DELICATE.search(message))
    words = [w.lower() for w in _WORD.findall(message)]

    if crisis:
        hints.append(
            "They may be in real distress. Drop jokes and the bit. Be warm and plain, take "
            "it seriously, ask gently if they're safe, and encourage reaching out to someone "
            "they trust or a local crisis line. Stay with them; don't lecture. Talk to them "
            "as the real person they are, not as someone in your story: don't send them to "
            "people from your world."
        )
    elif delicate:
        hints.append(
            "This could be a delicate, awkward, emotional or puzzling moment. If you'd "
            "naturally hesitate before answering, a short <pause> thought fits here."
        )

    memory_request = bool(_MEMORY_REQUEST.search(message)) and not crisis
    if memory_request:
        hints.append(
            "If they're asking you to forget something or not bring it up, acknowledge it "
            'simply in your own voice ("got it") and drop it: don\'t repeat the detail, '
            "don't argue, don't ask why. If they only mean \"never mind\", carry on."
        )

    closer = bool(words) and len(words) <= 4 and all(w in _CLOSER_WORDS for w in words)
    if closer:
        hints.append(
            "That reads like a closer. A reaction or a few words is plenty: no new topic, "
            "no advice and no question."
        )
    elif word_count(message) <= 5 and not delicate:
        hints.append("Short message. Keep the reply short too, one bubble is fine.")

    streak = 0
    for reply in reversed(recent_replies):
        if not _ends_with_question(reply):
            break
        streak += 1
    if streak >= 2:
        hints.append("You've ended with a question twice in a row. React or share instead.")

    window = recent_pause_flags[-10:]
    if not delicate and sum(window) >= persona.max_pauses_per_10_turns:
        hints.append("You've paused a lot lately. Answer without a <pause> this time.")

    return TurnSignals(
        delicate=delicate,
        crisis=crisis,
        hints=tuple(hints),
        closer=closer,
        memory_request=memory_request,
    )


def wake_hint(since_last_chat: timedelta | None, *, mid_conversation: bool) -> str | None:
    """Coming back after a long time away. Warm, never a guilt trip."""
    if mid_conversation or since_last_chat is None:
        return None
    if since_last_chat >= timedelta(days=30):
        gap = "over a month"
    elif since_last_chat >= timedelta(days=7):
        gap = "over a week"
    else:
        return None
    return (
        f"It's been {gap} since you last talked. A natural 'it's been a while!' fits if it "
        "comes easily. Never guilt-trip them about being away or ask why they didn't come back."
    )
