"""Structured model calls: ask for JSON, validate it, and never trust it unvalidated.

Providers try to return JSON matching the schema (natively where they can), but the app
is the judge. One repair attempt follows a validation failure; after that the call fails
and the caller keeps whatever it had before. Each attempt is recorded in the call log.
"""

import logging
from typing import Any

from pydantic import BaseModel, ValidationError

from chatty.providers.base import Provider, WorkerRequest
from chatty.spending import Spending

log = logging.getLogger(__name__)


class StructuredOutputError(Exception):
    """The model's output could not be validated, even after a repair attempt."""

    code = "invalid_output"


def json_schema(model: type[BaseModel]) -> dict:
    """The model's JSON schema, closed to extra keys, without decorative titles or
    the numeric and length limits structured-output modes don't accept."""
    schema = model.model_json_schema()
    _close(schema)
    return schema


# Validation keywords that providers' structured-output modes reject (Anthropic refuses
# minimum/maximum on integers, for one). They stay enforced by pydantic on the result.
_UNSUPPORTED = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
)


def _close(node: Any) -> None:
    if isinstance(node, dict):
        # Only keyword values are removed: in a "properties" map these names are fields.
        for key in ("title", *_UNSUPPORTED):
            if key in node and not isinstance(node[key], dict):
                node.pop(key)
        if node.get("type") == "object" and "properties" in node:
            node["additionalProperties"] = False
        for value in node.values():
            _close(value)
    elif isinstance(node, list):
        for value in node:
            _close(value)


async def call_structured[T: BaseModel](
    provider: Provider,
    spending: Spending,
    output: type[T],
    *,
    kind: str,
    system: str,
    prompt: str,
    max_tokens: int = 4096,
    effort: str = "low",
    session_id: str | None = None,
    persona_id: str | None = None,
) -> T:
    """Run one structured call (plus at most one repair) and return the validated result.

    Raises StructuredOutputError when the output never validates, and ProviderError when
    the provider fails. Nothing partial is ever returned.
    """
    schema = json_schema(output)
    attempt_prompt = prompt
    for attempt in (1, 2):
        request = WorkerRequest(
            system=system,
            prompt=attempt_prompt,
            schema=schema,
            max_tokens=max_tokens,
            effort=effort,
        )
        async with spending.track(kind, session_id=session_id, persona_id=persona_id) as call:
            call.effort = effort
            result = await provider.complete_json(request)
            call.usage = result.usage
            try:
                return output.model_validate_json(result.text)
            except ValidationError as exc:
                # The call itself worked; the log records that its output was unusable.
                call.outcome = "error"
                call.error_code = "invalid_output"
                problems = _summarize(exc)
        log.warning("%s output failed validation (attempt %d): %s", kind, attempt, problems)
        attempt_prompt = (
            f"{prompt}\n\nYour previous answer did not match the required JSON schema "
            f"({problems}). Reply again with only a JSON object that matches it."
        )
    raise StructuredOutputError(f"{kind} output did not validate")


def _summarize(exc: ValidationError) -> str:
    """Where validation failed, without echoing any of the model's content."""
    places = [".".join(str(p) for p in err["loc"]) or "(root)" for err in exc.errors()[:5]]
    return "problems at: " + ", ".join(places)
