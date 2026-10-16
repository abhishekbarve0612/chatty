"""Test doubles shared by several test modules."""

from chatty.pricing import UsagePart
from chatty.providers.base import ProviderEvent
from chatty.providers.fake import FakeProvider


async def collect(turn):
    return [e async for e in turn.stream()]


class PricedFake(FakeProvider):
    """Fake replies that report Haiku-priced usage, as a real provider would."""

    name = "priced-fake"

    async def stream(self, request):
        async for event in super().stream(request):
            if event.kind == "usage":
                yield ProviderEvent(
                    "usage", usage=(UsagePart("claude-haiku-5-5", input_tokens=2_000),)
                )
            elif event.kind == "done":
                yield ProviderEvent(
                    "done",
                    usage=(
                        UsagePart(
                            "claude-haiku-5-5",
                            input_tokens=2_000,
                            cache_read_tokens=1_000,
                            output_tokens=100,
                        ),
                    ),
                )
            else:
                yield event
