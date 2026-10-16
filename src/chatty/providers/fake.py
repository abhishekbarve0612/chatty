"""Deterministic offline speaker for tests and UI work without credentials."""

import asyncio
from collections.abc import AsyncIterator

from chatty.personas import PERSONAS
from chatty.pricing import UsagePart
from chatty.providers.base import ProviderEvent, SpeakerRequest


class FakeProvider:
    name = "fake"

    def __init__(self, replies: list[str] | None = None, *, chunk_delay: float = 0.02) -> None:
        self._replies = list(replies or [])
        self._chunk_delay = chunk_delay
        self.requests: list[SpeakerRequest] = []
        # Tests can hold generation open by clearing this event.
        self.release = asyncio.Event()
        self.release.set()

    async def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        self.requests.append(request)
        reply = self._replies.pop(0) if self._replies else self._improvise(request)
        # Rough token counts so the cost display has something to show; demo turns are free.
        prompt = len(request.stable_system) + len(request.volatile_system)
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

    async def aclose(self) -> None:
        return None

    @staticmethod
    def _improvise(request: SpeakerRequest) -> str:
        last = request.messages[-1].content.strip() if request.messages else ""
        hints = request.volatile_system
        if "real distress" in hints:
            return (
                "<pause>(this matters. slow down.)</pause>I'm really glad you told me."
                "<split>are you safe right now?"
            )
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
            return "<pause>(hm. careful here.)</pause>oh. that's a lot<split>want to talk about it?"
        if "closer" in hints:
            return "<react>👋</react>"
        if "Short message" in hints:
            return "ha, fair"
        words = [w for w in last.split() if len(w) > 3]
        topic = words[-1].strip("?.!,") if words else "that"
        return f"wait, tell me more about {topic}<split>(fake mode, no model connected)"
