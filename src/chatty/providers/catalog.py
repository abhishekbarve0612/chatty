"""Which providers exist, and how a model spec names one.

A model spec is "provider:model", for example "ollama:qwen3:8b",
"openrouter:meta-llama/llama-3.3-70b-instruct:free", "groq:llama-3.3-70b-versatile" or
"gemini:gemini-2.5-flash". A bare name ("claude-haiku-5-5") is a Claude model. Only the
first colon separates the provider, so model names may contain colons.
"""

from dataclasses import dataclass
from typing import Literal

JsonMode = Literal["schema", "object", "prompt"]


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    name: str
    kind: Literal["anthropic", "openai_compat"]
    base_url: str | None = None
    # Environment variables that may hold its API key, in order. Empty: no key needed.
    key_env: tuple[str, ...] = ()
    # Every model is free to run (local).
    free: bool = False
    # How structured output is first attempted; the adapter steps down on rejection.
    json: JsonMode = "schema"
    # Prompt caching: explicit (Anthropic) or automatic on the provider's side.
    caching: bool = False
    batch: bool = False

    @property
    def needs_key(self) -> bool:
        return bool(self.key_env)


PROVIDERS: dict[str, ProviderInfo] = {
    p.id: p
    for p in (
        ProviderInfo(
            "anthropic",
            "Anthropic",
            "anthropic",
            key_env=("CHATTY_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
            caching=True,
            batch=True,
        ),
        ProviderInfo(
            "ollama",
            "Ollama (local)",
            "openai_compat",
            base_url="http://localhost:11434/v1",
            free=True,
        ),
        ProviderInfo(
            "openrouter",
            "OpenRouter",
            "openai_compat",
            base_url="https://openrouter.ai/api/v1",
            key_env=("CHATTY_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
            caching=True,
        ),
        ProviderInfo(
            "groq",
            "Groq",
            "openai_compat",
            base_url="https://api.groq.com/openai/v1",
            key_env=("CHATTY_GROQ_API_KEY", "GROQ_API_KEY"),
            json="object",
        ),
        ProviderInfo(
            "gemini",
            "Google Gemini",
            "openai_compat",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            key_env=("CHATTY_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
            caching=True,
        ),
        ProviderInfo(
            "openai",
            "OpenAI",
            "openai_compat",
            base_url="https://api.openai.com/v1",
            key_env=("CHATTY_OPENAI_API_KEY", "OPENAI_API_KEY"),
            caching=True,
        ),
    )
}


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str

    @property
    def id(self) -> str:
        """Claude models keep their bare names (as usage and prices know them)."""
        return self.model if self.provider == "anthropic" else f"{self.provider}:{self.model}"


def parse(spec: str) -> ModelSpec:
    """Raises ValueError for an empty spec or an unknown provider prefix."""
    spec = spec.strip()
    prefix, sep, rest = spec.partition(":")
    if sep and prefix in PROVIDERS:
        if not rest:
            raise ValueError(f"no model named after {prefix}:")
        return ModelSpec(prefix, rest)
    if not spec:
        raise ValueError("empty model name")
    if sep and "/" not in prefix and not prefix.startswith("claude"):
        raise ValueError(f"unknown provider {prefix!r}; known: {', '.join(PROVIDERS)}")
    return ModelSpec("anthropic", spec)


def is_free(spec: ModelSpec, free_tier: frozenset[str] = frozenset()) -> bool:
    """Local models, OpenRouter's ":free" variants, and providers you've said you use on
    a free tier (CHATTY_FREE_TIER)."""
    info = PROVIDERS[spec.provider]
    return (
        info.free
        or spec.provider in free_tier
        or (spec.provider == "openrouter" and spec.model.endswith(":free"))
    )
