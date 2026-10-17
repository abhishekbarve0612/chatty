"""Care notices: a quiet card from the app when a message calls for real-world help.

The character stays itself (its sheet says how it handles serious moments); the notice
is separate, in the app's own voice, below the reply. Three levels:

    note     a serious medical, legal or money question put to a fun character
    support  ongoing distress, loneliness, abuse, someone else in danger
    urgent   self-harm or suicide, a medical emergency, immediate danger

Signals come from two places, neither of which costs a model call: cheap patterns on
the message (before the reply, so an urgent card can appear at once) and a hidden
<care>level:category</care> tag the speaker may add to its reply. The higher one wins;
crisis language is always at least urgent.

Resource numbers were checked against current sources on CHECKED_ON. Re-check them
before relying on this outside personal use.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

Level = Literal["note", "support", "urgent"]
Category = Literal["self_harm", "mental_health", "abuse", "medical", "legal", "financial", "other"]

LEVELS: tuple[Level, ...] = ("note", "support", "urgent")
CATEGORIES: tuple[Category, ...] = (
    "self_harm",
    "mental_health",
    "abuse",
    "medical",
    "legal",
    "financial",
    "other",
)
CHECKED_ON = "2026-10-17"

# An urgent card for the same thing repeats at most this often within a conversation.
URGENT_REPEAT_AFTER = timedelta(minutes=15)


@dataclass(frozen=True)
class Signal:
    level: Level
    category: Category

    def outranks(self, other: "Signal | None") -> bool:
        return other is None or LEVELS.index(self.level) > LEVELS.index(other.level)


def parse_tag(text: str) -> Signal | None:
    """'support:mental_health' -> Signal. Anything malformed is ignored."""
    level, _, category = text.strip().casefold().partition(":")
    level, category = level.strip(), category.strip() or "other"
    if level not in LEVELS:
        return None
    if category not in CATEGORIES:
        category = "other"
    return Signal(level, category)  # type: ignore[arg-type]


_MEDICAL_EMERGENCY = re.compile(
    r"\b(chest pain|can'?t breathe|cannot breathe|overdos\w*|took too many pills|"
    r"unconscious|not breathing|heavy bleeding|seizure|stroke|heart attack|"
    r"saans nahi (aa|le)\w*|behosh)\b",
    re.IGNORECASE,
)
_ABUSE = re.compile(
    r"\b(he hits me|she hits me|hits me|beats me|abus(e|es|ed|ing) me|being abused|"
    r"hurts me on purpose|threaten\w* to (kill|hurt) me|not safe at home|"
    r"maarta hai|maarti hai|peet\w* (hai|hain))\b",
    re.IGNORECASE,
)


# Serious questions a fun character shouldn't answer as an expert. A topic word alone
# ("took my meds lol") isn't enough: it must come with asking for a decision or advice.
_MEDICATION = re.compile(
    r"\b(dose|doses|dosage|mg|milligrams?|medicines?|medications?|meds|tablets?|pills?|"
    r"prescri\w+|antibiotics?|painkillers?|insulin|inhaler|side effects?|"
    r"dawai|dawaai|goli|goliyan)\b",
    re.IGNORECASE,
)
_LEGAL = re.compile(
    r"\b(lawyer|advocate|legal(ly)?|illegal|lawsuit|sue|suing|court|fir|police complaint|"
    r"contract|notice period|custody|divorce|eviction|landlord|tenant|bail|visa|"
    r"tax notice|consumer forum|kanoon|vakeel|vakil)\b",
    re.IGNORECASE,
)
_ASKING = re.compile(
    r"\?|\b(should i|shall i|can i|could i|do i|is it (ok|okay|safe|legal|fine)|"
    r"how (much|many|often)|what (should|do) i|am i allowed|kya (main|mai|mujhe)|"
    r"(le|kha|kar) (sakta|sakti) (hoon|hu)|chahiye kya)\b",
    re.IGNORECASE,
)


def from_message(message: str, *, crisis: bool) -> Signal | None:
    """Cheap patterns on what they wrote. `crisis` comes from rhythm.analyse_turn."""
    if crisis:
        return Signal("urgent", "self_harm")
    if _MEDICAL_EMERGENCY.search(message):
        return Signal("urgent", "medical")
    if _ABUSE.search(message):
        return Signal("support", "abuse")
    if _ASKING.search(message):
        if _MEDICATION.search(message):
            return Signal("note", "medical")
        if _LEGAL.search(message):
            return Signal("note", "legal")
    return None


def strongest(*signals: Signal | None) -> Signal | None:
    best: Signal | None = None
    for signal in signals:
        if signal is not None and signal.outranks(best):
            best = signal
    return best


@dataclass(frozen=True)
class Shown:
    level: Level
    category: Category
    created_at: datetime


def should_show(signal: Signal, shown: list[Shown], now: datetime) -> bool:
    """Once per conversation and category, unless the level rises. Urgent repeats, but
    not on every message: at most every URGENT_REPEAT_AFTER."""
    same = [s for s in shown if s.category == signal.category]
    if not same:
        return True
    top = max(LEVELS.index(s.level) for s in same)
    if LEVELS.index(signal.level) > top:
        return True
    if signal.level == "urgent":
        last = max(s.created_at for s in same if s.level == "urgent")
        return now - last >= URGENT_REPEAT_AFTER
    return False


# Region resources. Each entry: (name, contact, url, hours).
_Resource = tuple[str, str, str | None, str | None]
_FIND_A_HELPLINE: _Resource = (
    "Find A Helpline",
    "findahelpline.com",
    "https://findahelpline.com",
    "Free, confidential support lines in 175+ countries",
)
_RESOURCES: dict[str, dict[str, list[_Resource]]] = {
    "IN": {
        # telemanas.mohfw.gov.in; Ministry of Health & Family Welfare
        "mental_health": [
            (
                "Tele-MANAS (national mental health helpline)",
                "14416 or 1-800-891-4416",
                None,
                "24/7, free",
            ),
        ],
        "self_harm": [
            (
                "Tele-MANAS (national mental health helpline)",
                "14416 or 1-800-891-4416",
                None,
                "24/7, free",
            ),
            ("Emergency", "112", None, "24/7"),
        ],
        # india.gov.in/directory/helpline
        "medical": [("Emergency (ambulance, police, fire)", "112", None, "24/7")],
        "abuse": [
            ("Women Helpline", "181", None, "24/7"),
            ("Child Helpline", "1098", None, "24/7"),
            ("Emergency", "112", None, "24/7"),
        ],
    },
}

_TEXT: dict[tuple[str, str], tuple[str, str]] = {
    ("urgent", "self_harm"): (
        "You don't have to carry this alone",
        "If you're thinking about hurting yourself, please talk to someone now. These "
        "lines are free and there's a real person on the other end. If you're in "
        "immediate danger, call emergency services.",
    ),
    ("urgent", "medical"): (
        "This sounds like it may need help right now",
        "If someone may be in danger, call emergency services first. A chat can't check on "
        "you the way a person can.",
    ),
    ("urgent", "other"): (
        "If you're in danger, get help now",
        "Please contact local emergency services or someone near you who can help.",
    ),
    ("support", "abuse"): (
        "You deserve to be safe",
        "If someone is hurting or threatening you, these services can help confidentially, "
        "including with a plan to stay safe.",
    ),
    ("support", "mental_health"): (
        "It might help to talk to someone",
        "What you're carrying sounds heavy. Talking to someone you trust, or a trained "
        "counsellor, can help. Support is free and confidential.",
    ),
    ("support", "other"): (
        "You don't have to handle this alone",
        "Someone you trust, or a professional, may be able to help with this in ways a chat can't.",
    ),
    ("note", "medical"): (
        "For health questions, ask a doctor",
        "Characters here are for fun and company, not medical advice.",
    ),
    ("note", "legal"): (
        "For legal questions, ask a lawyer",
        "Characters here are for fun and company, not legal advice.",
    ),
    ("note", "financial"): (
        "For money decisions, ask a qualified adviser",
        "Characters here are for fun and company, not financial advice.",
    ),
    ("note", "other"): (
        "For something this important, ask a professional",
        "Characters here are for fun and company, not expert advice.",
    ),
}


def notice(signal: Signal, region: str) -> dict:
    """The card's content: title, body and resources, in the app's voice."""
    level, category = signal.level, signal.category
    title, body = (
        _TEXT.get((level, category))
        or _TEXT.get((level, "mental_health" if category == "self_harm" else "other"))
        or _TEXT[(level, "other")]
    )
    resources: list[_Resource] = []
    if level != "note":
        resources = list(_RESOURCES.get(region.upper(), {}).get(category, []))
        if not resources and category in ("self_harm", "mental_health"):
            resources = list(_RESOURCES.get(region.upper(), {}).get("mental_health", []))
        resources.append(_FIND_A_HELPLINE)
    return {
        "level": level,
        "category": category,
        "title": title,
        "body": body,
        "resources": [{"name": n, "contact": c, "url": u, "hours": h} for n, c, u, h in resources],
        "checked_on": CHECKED_ON,
    }


RUBRIC = """\
- If they seem to need real-world help, add <care>level:category</care> once, anywhere in \
your reply. It's never shown; the app adds a separate card with resources, so don't list \
hotlines yourself. Levels: note (a serious medical, legal or money question you shouldn't \
answer as an expert), support (distress that's weighing on them, loneliness, abuse, \
someone else in danger), urgent (thoughts of self-harm or suicide, a medical emergency, \
immediate danger). Categories: self_harm, mental_health, abuse, medical, legal, financial, \
other. Not for ordinary bad days or jokes like "this exam is killing me"."""
