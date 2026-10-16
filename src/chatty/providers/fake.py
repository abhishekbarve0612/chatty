"""Deterministic offline speaker for tests and UI work without credentials."""

import asyncio
from collections.abc import AsyncIterator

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
        lines = _HINGLISH if "Language: Hinglish" in request.stable_system else _ENGLISH
        if "real distress" in hints:
            return lines["crisis"]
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
        "<pause>(this matters. slow down.)</pause>I'm really glad you told me."
        "<split>are you safe right now?"
    ),
    "delicate": "<pause>(hm. careful here.)</pause>oh. that's a lot<split>want to talk about it?",
    "short": "ha, fair",
    "that": "that",
    "more": "wait, tell me more about {topic}<split>(fake mode, no model connected)",
}

_HINGLISH = {
    "crisis": (
        "<pause>(ye serious hai. dhyaan se.)</pause>acha kiya jo tumne bataya."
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
