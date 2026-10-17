"""Deterministic offline speaker for tests and UI work without credentials."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

from chatty.personas import PERSONAS
from chatty.pricing import UsagePart
from chatty.providers.base import (
    ProviderEvent,
    SpeakerRequest,
    WorkerRequest,
    WorkerResult,
)


class FakeProvider:
    name = "fake"
    model = "fake"

    def __init__(
        self,
        replies: list[str] | None = None,
        *,
        chunk_delay: float = 0.02,
        json_replies: list[str] | None = None,
    ) -> None:
        self._replies = list(replies or [])
        self._json_replies = list(json_replies or [])
        self._chunk_delay = chunk_delay
        self.requests: list[SpeakerRequest] = []
        self.worker_requests: list[WorkerRequest] = []
        # Tests can hold generation open by clearing this event.
        self.release = asyncio.Event()
        self.release.set()

    async def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        self.requests.append(request)
        reply = self._replies.pop(0) if self._replies else self._improvise(request)
        # Rough token counts so the cost display has something to show; demo turns are free.
        prompt = len(request.stable_system) + len(request.slow_system)
        prompt += len(request.volatile_system)
        prompt += sum(len(m.content) for m in request.messages)
        start = UsagePart("fake", input_tokens=prompt // 4)
        yield ProviderEvent("usage", usage=(start,))
        await self.release.wait()
        for i in range(0, len(reply), 6):
            if self._chunk_delay:
                await asyncio.sleep(self._chunk_delay)
            yield ProviderEvent("text", reply[i : i + 6])
        done = UsagePart("fake", input_tokens=start.input_tokens, output_tokens=len(reply) // 4)
        yield ProviderEvent("done", usage=(done,))

    async def complete_json(self, request: WorkerRequest) -> WorkerResult:
        """Queued JSON replies in order, then an empty object (which may not validate)."""
        self.worker_requests.append(request)
        await self.release.wait()
        text = self._json_replies.pop(0) if self._json_replies else _improvise_json(request)
        usage = UsagePart(
            "fake",
            input_tokens=(len(request.system) + len(request.prompt)) // 4,
            output_tokens=len(text) // 4,
        )
        return WorkerResult(text=text, usage=(usage,))

    async def aclose(self) -> None:
        return None

    @staticmethod
    def _improvise(request: SpeakerRequest) -> str:
        last = request.messages[-1].content.strip() if request.messages else ""
        hints = request.volatile_system
        lines = _HINGLISH if "Language: Hinglish" in request.stable_system else _ENGLISH
        if "real distress" in hints:
            return lines["crisis"]
        persona = next(
            (
                p
                for p in PERSONAS.values()
                if request.stable_system.startswith(f"You are {p.name}.")
            ),
            None,
        )
        if persona is not None:
            if "closer" in hints:
                return "<react>👋</react>"
            if lines is _HINGLISH:
                character_lines = _CAST_HINGLISH[persona.id]
                if "delicate" in hints:
                    return character_lines["delicate"]
                if last.casefold().strip(" .!?") == "i skipped studying again":
                    return character_lines["study"]
                if "Short message" in hints:
                    return character_lines["short"]
                words = [w for w in last.split() if len(w) > 3]
                topic = words[-1].strip("?.!,") if words else lines["that"]
                return character_lines["more"].format(topic=topic)
            if "delicate" in hints:
                return {
                    "shinchan": "<pause>(oh. no jokes.)</pause>That sounds bad. "
                    "Can I sit with you a little?",
                    "chung-myung": "<pause>(this isn't a fight to win.)</pause>All right. "
                    "I'm listening. Tell me what happened.",
                    "frieren": "<pause>(this matters to them.)</pause>You don't have to "
                    "find the right words immediately. I'm here.",
                    "maomao": "<pause>(careful. this matters.)</pause>That sounds difficult. "
                    "Would company help, or something practical?",
                }[persona.id]
            if last.casefold().strip(" .!?") == "i skipped studying again":
                return persona.examples[0].reply
            if "Short message" in hints:
                return {
                    "shinchan": "Hehe. Snack break?",
                    "chung-myung": "Hah. Go on.",
                    "frieren": "Mm. I'm listening.",
                    "maomao": "Interesting. A little context would help.",
                }[persona.id]
            words = [w for w in last.split() if len(w) > 3]
            topic = words[-1].strip("?.!,") if words else "that"
            return {
                "shinchan": f"Is {topic} the fun part? I vote for the fun part.",
                "chung-myung": f"All right, tell me about {topic}. I'll save the lecture.",
                "frieren": f"You mentioned {topic}. I'd like to hear a little more.",
                "maomao": f"What about {topic} caught your attention?",
            }[persona.id]
        if "delicate" in hints:
            return lines["delicate"]
        if "closer" in hints:
            return "<react>👋</react>"
        if "Short message" in hints:
            return lines["short"]
        words = [w for w in last.split() if len(w) > 3]
        topic = words[-1].strip("?.!,") if words else lines["that"]
        return lines["more"].format(topic=topic)


_ENGLISH = {
    "crisis": (
        "<pause>(this matters. slow down.)</pause><care>urgent:self_harm</care>"
        "I'm really glad you told me."
        "<split>are you safe right now?"
    ),
    "delicate": "<pause>(hm. careful here.)</pause>oh. that's a lot<split>want to talk about it?",
    "short": "ha, fair",
    "that": "that",
    "more": "wait, tell me more about {topic}<split>(fake mode, no model connected)",
}

_HINGLISH = {
    "crisis": (
        "<pause>(ye serious hai. dhyaan se.)</pause><care>urgent:self_harm</care>"
        "acha kiya jo tumne bataya."
        "<split>abhi tum safe ho?"
    ),
    "delicate": (
        "<pause>(hmm. dheere se.)</pause>arre. ye toh bahut hai"
        "<split>baat karni hai iske baare mein?"
    ),
    "short": "haha, sahi",
    "that": "uske",
    "more": "ruko, {topic} ke baare mein aur batao<split>(fake mode, koi model connected nahi)",
}

_CAST_HINGLISH = {
    "shinchan": {
        "delicate": "<pause>(oh. ab mazaak nahi.)</pause>Ye toh bura hua. "
        "Thodi der tumhare paas baithoon?",
        "study": "Aaj book ko tumhari padhai karni chahiye. Tum toh poori mystery ho!",
        "short": "Hehe. Snack break?",
        "more": "Acha, {topic} ke baare mein aur batao. Isme snacks hain?",
    },
    "chung-myung": {
        "delicate": "<pause>(ye jeetne wali ladai nahi hai.)</pause>Theek hai. "
        "Batao kya hua. Mazaak baad mein.",
        "study": "Phir se? Tumhare excuses ki practice tumse zyada hai. "
        "<split>Book kholo. Ek page.",
        "short": "Hah. Aage bolo.",
        "more": "Acha, {topic} ke baare mein aur batao. Lecture baad mein.",
    },
    "frieren": {
        "delicate": "<pause>(ye inke liye important hai.)</pause>Abhi sahi words "
        "dhoondhna zaroori nahi. Main yahin hoon.",
        "study": "Shuru karna mushkil tha? Kabhi kabhi kaam se bachne mein "
        "usse zyada waqt lag jaata hai.",
        "short": "Hmm. Main yahin hoon.",
        "more": "Hmm, {topic} ke baare mein aur batao. Chhoti baatein bhi interesting hoti hain.",
    },
    "maomao": {
        "delicate": "<pause>(dhyaan se. ye important hai.)</pause>Ye mushkil lag raha hai. "
        "Saath chahiye, ya kuch practical madad?",
        "study": "Subject se bachna tha, ya usme galti hone ki feeling se? "
        "Dono alag problems hain.",
        "short": "Interesting. Thoda context milega?",
        "more": "{topic} ke baare mein aur batao. Kis detail ne dhyaan kheencha?",
    },
}


_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _improvise_json(request: WorkerRequest) -> str:
    """Crude but valid answers for memory work, so offline runs exercise the pipeline.

    Consolidation keeps each substantial thing they said as a note and turns a named
    weekday into a dated thread. A fold returns a fixed gist. Anything else gets {}.
    """
    fields = set(request.schema.get("properties", {}))
    if {"notes", "threads"} <= fields:
        return json.dumps(_consolidate(request.prompt))
    if fields == {"summary"}:
        return json.dumps({"summary": "They chatted about a few things for a while."})
    return "{}"


def _consolidate(prompt: str) -> dict:
    match = re.search(r"Conversation date: \w+ (\d+ \w+ \d{4})", prompt)
    day = datetime.strptime(match[1], "%d %B %Y").date() if match else None
    said = [
        line[len("them: ") :]
        for line in prompt.split("The conversation:", 1)[-1].splitlines()
        if line.startswith("them: ")
    ]
    notes, threads = [], []
    for text in said:
        if len(text.split()) < 5:
            continue
        notes.append({"op": "add", "kind": "event", "origin": "user_said", "gist": text[:100]})
        lowered = text.casefold()
        weekday = next((d for d in _WEEKDAYS if d in lowered), None)
        if weekday and day:
            ahead = (_WEEKDAYS.index(weekday) - day.weekday()) % 7 or 7
            due = day + timedelta(days=ahead)
            threads.append({"op": "add", "summary": text[:100], "due_on": due.isoformat()})
    # Fading memories blur by keeping only their first few words.
    fade = []
    for match in re.finditer(r"^- fade (\d+) \(step \d of 3\): (.+?)(?: — .*)?$", prompt, re.M):
        words = match[2].split()
        fade.append({"id": int(match[1]), "gist": " ".join(words[: max(3, len(words) // 2)])})
    return {
        "notes": notes[:5],
        "threads": threads[:3],
        "summary": f"They talked about: {notes[0]['gist']}" if notes else "",
        "fade": fade[:5],
    }
