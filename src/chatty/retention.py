"""How long a finished conversation's raw transcript stays vivid.

People remember a long, heartfelt talk in detail for days, and a quick "hey, how's it
going" barely past the evening. The window scales with the conversation's depth instead
of a fixed 24 hours. In a later phase, consolidation turns the transcript into gist
memories; the window only controls how long the verbatim version lingers.
"""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class SessionStats:
    exchanges: int  # user messages
    user_words: int
    delicate_messages: int
    pauses: int


@dataclass(frozen=True)
class Retention:
    depth: float  # 0..1
    tier: str
    window: timedelta


def depth_score(stats: SessionStats) -> float:
    score = (
        0.35 * min(1.0, stats.exchanges / 30)
        + 0.25 * min(1.0, stats.user_words / 1500)
        + 0.30 * min(1.0, stats.delicate_messages / 3)
        + 0.10 * min(1.0, stats.pauses / 2)
    )
    return round(min(1.0, score), 3)


def retention_for(stats: SessionStats, *, max_hours: int) -> Retention:
    depth = depth_score(stats)
    if depth < 0.25:
        tier, hours = "light", 3
    elif depth < 0.6:
        tier, hours = "medium", 24
    else:
        tier, hours = "deep", 72
    return Retention(depth=depth, tier=tier, window=timedelta(hours=min(hours, max_hours)))
