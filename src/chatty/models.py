"""Which model does each kind of work, and the model picker behind /api/models.

Each role (speaker, memory, judge, careful) names a model spec (providers/catalog.py).
The app hands every component a RoleProvider: a stand-in that looks up the role's
current model on every call. So a model picked in the UI applies from the next reply
(speaker) or the next background job (memory), and nothing has to be rebuilt.
Roles on the same model share one provider.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from chatty.config import Role, Settings
from chatty.errors import TurnRejected
from chatty.pricing import PRICES_AS_OF, rate_for
from chatty.providers.base import (
    Provider,
    ProviderEvent,
    SpeakerRequest,
    WorkerRequest,
    WorkerResult,
)
from chatty.providers.catalog import PROVIDERS, ModelSpec, is_free, parse
from chatty.store import Store

ROLES: tuple[Role, ...] = ("speaker", "memory", "judge", "careful")
# Roles the picker may change; the others follow configuration.
PICKABLE: dict[Role, str] = {"speaker": "speaker_model", "memory": "memory_model"}


def build_provider(settings: Settings, role: Role = "speaker", *, spec: str | None = None):
    """A provider for one model spec (by default, the role's configured model)."""
    if settings.provider == "fake":
        from chatty.providers.fake import FakeProvider

        return FakeProvider()
    model = parse(spec or settings.model_for(role))
    if model.provider == "anthropic":
        from chatty.providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(
            model.model, fallbacks=settings.fallbacks, api_key=settings.api_key("anthropic")
        )
    from chatty.providers.openai_compat import OpenAICompatProvider

    info = PROVIDERS[model.provider]
    return OpenAICompatProvider(
        model,
        base_url=settings.base_url(model.provider) or info.base_url or "",
        api_key=settings.api_key(model.provider),
        free=is_free(model, settings.free_tiers),
    )


@dataclass(frozen=True)
class ModelRoles:
    """Which provider serves each kind of work."""

    speaker: Provider
    memory: Provider
    judge: Provider
    careful: Provider


class Router:
    def __init__(
        self,
        settings: Settings,
        *,
        store: Store | None = None,
        factory: Callable[[str], Provider] | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._factory = factory or (lambda spec: build_provider(settings, spec=spec))
        self._picked: dict[Role, str] = {}
        self._providers: dict[str, Provider] = {}
        self.roles = ModelRoles(*(RoleProvider(self, role) for role in ROLES))

    async def load(self) -> None:
        """Read the models picked in the UI. Ones that no longer parse are ignored."""
        if self._store is None:
            return
        for role, key in PICKABLE.items():
            value = await self._store.get_setting(key)
            if value:
                try:
                    self._picked[role] = parse(value).id
                except ValueError:
                    pass

    def spec(self, role: Role) -> str:
        s = self._settings
        speaker = self._picked.get("speaker") or s.model
        if role == "speaker":
            return parse(speaker).id
        if role == "memory":
            return parse(self._picked.get("memory") or s.memory_model or speaker).id
        if role == "judge":
            return parse(s.judge_model or speaker).id
        return parse(s.careful_model or speaker).id

    def get(self, role: Role) -> Provider:
        spec = self.spec(role)
        if spec not in self._providers:
            self._providers[spec] = self._factory(spec)
        return self._providers[spec]

    async def choose(self, role: Role, spec: str | None) -> None:
        """Pick a model for a role, or go back to the configured one with None."""
        key = PICKABLE.get(role)
        if key is None:
            raise TurnRejected("bad_setting", f"The {role} model can't be picked.", 422)
        if spec is None:
            self._picked.pop(role, None)
            if self._store is not None:
                await self._store.delete_setting(key)
            return
        try:
            model = parse(spec)
        except ValueError as exc:
            raise TurnRejected("bad_setting", f"{key}: {exc}.", 422) from exc
        if self._settings.provider != "fake" and self._configured(model.provider) is False:
            name = PROVIDERS[model.provider].name
            raise TurnRejected(
                "provider_not_configured", f"{name} needs an API key in .env first.", 422
            )
        self._picked[role] = model.id
        if self._store is not None:
            await self._store.set_setting(key, model.id)

    def _configured(self, provider: str) -> bool | None:
        """Whether its key is set. None for Anthropic without a key: the SDK may still
        find a login profile."""
        info = PROVIDERS[provider]
        if not info.needs_key:
            return True
        if self._settings.api_key(provider):
            return True
        return None if provider == "anthropic" else False

    def catalog(self) -> dict[str, Any]:
        """For the model picker: roles, providers, and the models worth offering."""
        s = self._settings
        in_use: dict[str, list[Role]] = {}
        for role in ROLES:
            in_use.setdefault(self.spec(role), []).append(role)
        claude = [m for m in _CLAUDE_OFFERED if rate_for(m, 0)]
        specs: list[str] = []
        for spec in (*in_use, *claude, *s.offered_models):
            try:
                model_id = parse(spec).id
            except ValueError:
                continue
            if model_id not in specs:
                specs.append(model_id)
        return {
            "demo": s.provider == "fake",
            "roles": {
                role: {
                    "model": self.spec(role),
                    "picked": role in self._picked,
                    "pickable": role in PICKABLE,
                }
                for role in ROLES
            },
            "memory_batch": s.memory_batch,
            "prices_as_of": PRICES_AS_OF,
            "providers": [
                {
                    "id": info.id,
                    "name": info.name,
                    "configured": self._configured(info.id),
                    "free": info.free or info.id in s.free_tiers,
                    "base_url": s.base_url(info.id) or info.base_url,
                }
                for info in PROVIDERS.values()
            ],
            "models": [self._model_view(parse(m), in_use.get(m, [])) for m in specs],
        }

    def _model_view(self, model: ModelSpec, roles: list[Role]) -> dict[str, Any]:
        info = PROVIDERS[model.provider]
        free = is_free(model, self._settings.free_tiers)
        return {
            "id": model.id,
            "provider": model.provider,
            "name": model.model,
            "free": free,
            "priced": free or rate_for(model.id, 0) is not None,
            "available": self._configured(model.provider) is not False,
            "in_use": roles,
            "capabilities": {
                "streaming": True,
                "json": info.json,  # schema | object | prompt: how JSON is first asked for
                "batch": info.batch,
                "caching": info.caching,
            },
        }

    async def aclose(self) -> None:
        for provider in self._providers.values():
            await provider.aclose()
        self._providers.clear()


# Claude models offered in the picker by default (others still work by name).
_CLAUDE_OFFERED = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-1")


class RoleProvider:
    """Stands in for whichever provider serves a role right now."""

    def __init__(self, router: Router, role: Role) -> None:
        self._router = router
        self.role = role

    @property
    def current(self) -> Provider:
        return self._router.get(self.role)

    @property
    def name(self) -> str:
        return self.current.name

    @property
    def model(self) -> str:
        return self.current.model

    @property
    def supports_batch(self) -> bool:
        return bool(getattr(self.current, "supports_batch", False))

    def stream(self, request: SpeakerRequest) -> AsyncIterator[ProviderEvent]:
        return self.current.stream(request)

    async def complete_json(self, request: WorkerRequest) -> WorkerResult:
        return await self.current.complete_json(request)

    async def submit_json(self, request: WorkerRequest, custom_id: str) -> str:
        return await self.current.submit_json(request, custom_id)

    async def collect_json(self, batch_id: str) -> WorkerResult | None:
        return await self.current.collect_json(batch_id)

    async def aclose(self) -> None:
        """The router owns the providers."""
