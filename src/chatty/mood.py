"""A light, drifting mood per character. No model calls, two numbers.

Valence (-1 sad .. 1 bright) and energy (0 tired .. 1 lively) start at the character's
baseline, lean a little toward what the person brings (their good news lifts it, their
hard moments sober it), and drift back to baseline over a few hours. So a character met
again the next day is itself again, and one mid-conversation still carries the mood.

Only a noticeable departure from baseline reaches the prompt, as one plain line; the
character is told to let it colour its tone, not to announce it.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

HALF_LIFE = timedelta(hours=3)
NOTICEABLE = 0.15

# Each character's resting mood: (valence, energy).
BASELINES: dict[str, tuple[float, float]] = {
    "shinchan": (0.6, 0.9),
    "chung-myung": (0.3, 0.8),
    "frieren": (0.1, 0.3),
    "maomao": (0.0, 0.5),
}
_DEFAULT = (0.2, 0.5)

_POSITIVE = re.compile(
    r"\b(haha+|lol|lmao|yay+|yes+s|excited|great news|good news|got the job|got in|passed|"
    r"nailed it|so happy|love (it|this)|amazing|awesome|best day|mast|maza aa gaya|"
    r"bahut khush)\b|[😂🤣🎉😄😁🥳]",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Mood:
    valence: float
    energy: float
    at: datetime


def baseline(persona_id: str) -> tuple[float, float]:
    return BASELINES.get(persona_id, _DEFAULT)


def settle(mood: Mood | None, persona_id: str, now: datetime) -> Mood:
    """The mood now: what it was, drifted back toward baseline for the time passed."""
    base_v, base_e = baseline(persona_id)
    if mood is None:
        return Mood(base_v, base_e, now)
    keep = math.pow(0.5, max((now - mood.at).total_seconds(), 0) / HALF_LIFE.total_seconds())
    return Mood(
        base_v + (mood.valence - base_v) * keep,
        base_e + (mood.energy - base_e) * keep,
        now,
    )


def nudge(mood: Mood, message: str, *, delicate: bool) -> Mood:
    """Lean a little toward what they just brought."""
    valence, energy = mood.valence, mood.energy
    if delicate:
        valence -= 0.25
        energy -= 0.1
    elif _POSITIVE.search(message):
        valence += 0.15
        energy += 0.1
    return Mood(max(-1.0, min(1.0, valence)), max(0.0, min(1.0, energy)), mood.at)


def describe(mood: Mood, persona_id: str) -> str | None:
    """One line for the prompt, or nothing when the mood is just the usual."""
    base_v, base_e = baseline(persona_id)
    dv, de = mood.valence - base_v, mood.energy - base_e
    parts: list[str] = []
    if dv <= -0.4:
        parts.append("quite subdued, still with what they told you")
    elif dv <= -NOTICEABLE:
        parts.append("a little more serious than usual")
    elif dv >= NOTICEABLE:
        parts.append("in a brighter mood than usual")
    if de <= -NOTICEABLE:
        parts.append("a bit low on energy")
    elif de >= NOTICEABLE:
        parts.append("more lively than usual")
    if not parts:
        return None
    return " and ".join(parts)
