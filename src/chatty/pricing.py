"""What each reply costs, from the token usage the provider reports.

Prices are Anthropic list prices in USD per million tokens, copied from the pricing page
on PRICES_AS_OF. They are estimates of what a turn costs at list price: the real bill
can differ (discounts, regional pricing, price changes), so the UI always shows the date.

Models on other providers (providers/openai_compat.py) are named "provider:model". A
local or free-tier one is marked free by its provider and costs $0 with status "free";
any other is "unpriced" unless it has a rate here. A provider that didn't report usage
gives an "unknown" cost, never $0.
"""

from dataclasses import dataclass, field
from typing import Literal

PRICES_AS_OF = "2026-10-16"
PRICE_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"

CostStatus = Literal["exact", "partial", "unpriced", "demo", "unknown", "free"]

# The Message Batches API bills every token at half price.
BATCH_DISCOUNT = 0.5


@dataclass(frozen=True)
class Rate:
    """USD per million tokens. Cache writes use the 5-minute TTL the speaker requests."""

    input: float
    cache_write: float
    cache_read: float
    output: float


_RATES: dict[str, Rate] = {
    "claude-fable-5-1": Rate(10.0, 12.5, 0.25, 50.0),
    "claude-fable-5": Rate(10.0, 12.5, 1.0, 50.0),
    "claude-opus-5-5": Rate(4.0, 5.0, 0.20, 20.0),
    "claude-opus-5": Rate(5.0, 6.25, 0.50, 25.0),
    "claude-opus-4-8": Rate(5.0, 6.25, 0.50, 25.0),
    "claude-sonnet-5-5": Rate(2.0, 2.5, 0.10, 10.0),
    "claude-sonnet-5": Rate(2.0, 2.5, 0.20, 10.0),
    "claude-haiku-5-5": Rate(0.10, 0.125, 0.01, 0.50),
    "claude-haiku-4-5": Rate(1.0, 1.25, 0.10, 5.0),
}
# Claude Haiku 5.5 charges more when a single prompt exceeds 100,000 tokens.
_LONG_PROMPT = {"claude-haiku-5-5": (100_000, Rate(0.50, 0.625, 0.05, 2.50))}


def rate_for(model: str, prompt_tokens: int) -> Rate | None:
    long = _LONG_PROMPT.get(model)
    if long and prompt_tokens > long[0]:
        return long[1]
    return _RATES.get(model)


@dataclass(frozen=True)
class UsagePart:
    """One model call's tokens. output_tokens is None when the stream was cut short."""

    model: str
    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int | None = None
    # A local or free-tier model: no charge whatever the tokens.
    free: bool = False
    # False when the provider sent no usage at all: the tokens (and cost) are unknown.
    reported: bool = True
    # Run through a batch API, at BATCH_DISCOUNT.
    batch: bool = False


@dataclass(frozen=True)
class Cost:
    status: CostStatus
    usd: float | None  # a lower bound when status is "partial"
    model: str | None = None
    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int | None = None
    # Spend split by kind, to explain the number.
    parts_usd: dict[str, float] = field(default_factory=dict)
    # What the same turn would have cost with no prompt caching.
    uncached_usd: float | None = None

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "usd": self.usd,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "output_tokens": self.output_tokens,
            "parts_usd": self.parts_usd,
            "uncached_usd": self.uncached_usd,
        }


def _round(value: float) -> float:
    return round(value, 8)


def price(parts: tuple[UsagePart, ...], *, demo: bool = False) -> Cost:
    """Price a turn. Every part is priced at its own model's rate."""
    if not parts:
        return Cost(status="demo" if demo else "unknown", usd=0.0 if demo else None)

    totals = {
        "input_tokens": sum(p.input_tokens for p in parts),
        "cache_write_tokens": sum(p.cache_write_tokens for p in parts),
        "cache_read_tokens": sum(p.cache_read_tokens for p in parts),
    }
    outputs = [p.output_tokens for p in parts]
    output_tokens = None if any(o is None for o in outputs) else sum(outputs)
    model = parts[-1].model
    if demo:
        return Cost(status="demo", usd=0.0, model=model, output_tokens=output_tokens, **totals)
    if all(p.free for p in parts):
        return Cost(status="free", usd=0.0, model=model, output_tokens=output_tokens, **totals)
    if any(not p.reported and not p.free for p in parts):
        return Cost(status="unknown", usd=None, model=model, output_tokens=None, **totals)

    split = {"input": 0.0, "cache_write": 0.0, "cache_read": 0.0, "output": 0.0}
    uncached = 0.0
    for part in parts:
        if part.free:
            continue
        prompt = part.input_tokens + part.cache_write_tokens + part.cache_read_tokens
        rate = rate_for(part.model, prompt)
        if rate is None:
            return Cost(
                status="unpriced", usd=None, model=model, output_tokens=output_tokens, **totals
            )
        k = BATCH_DISCOUNT if part.batch else 1.0
        split["input"] += k * part.input_tokens * rate.input / 1e6
        split["cache_write"] += k * part.cache_write_tokens * rate.cache_write / 1e6
        split["cache_read"] += k * part.cache_read_tokens * rate.cache_read / 1e6
        split["output"] += k * (part.output_tokens or 0) * rate.output / 1e6
        uncached += k * (prompt * rate.input + (part.output_tokens or 0) * rate.output) / 1e6

    return Cost(
        status="partial" if output_tokens is None else "exact",
        usd=_round(sum(split.values())),
        model=model,
        output_tokens=output_tokens,
        parts_usd={k: _round(v) for k, v in split.items()},
        uncached_usd=_round(uncached),
        **totals,
    )


def price_table() -> dict:
    return {
        "as_of": PRICES_AS_OF,
        "source": PRICE_SOURCE,
        "batch_discount": BATCH_DISCOUNT,
        "per_million_tokens": {
            model: {
                "input": r.input,
                "cache_write": r.cache_write,
                "cache_read": r.cache_read,
                "output": r.output,
            }
            for model, r in _RATES.items()
        },
    }
