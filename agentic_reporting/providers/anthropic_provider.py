"""Claude via the Anthropic SDK — shared by the direct API and AWS Bedrock.

Structured output walks a ladder, strongest guarantee first, and records which rung
succeeded in ``LLMResponse.structured_mode``:

1. ``native``      — ``client.messages.parse(output_format=Schema)``: the SDK constrains
                     decoding and returns a validated instance in ``.parsed_output``.
2. ``json_schema`` — ``messages.create(output_config={"format": {"type": "json_schema",
                     ...}})`` for SDK/platform combinations without ``parse``.
3. ``prompt``      — the schema is appended to the system prompt, the reply is validated
                     with ``model_validate_json``, and one repair round-trip quotes the
                     validation error back to the model.

A rung is skipped only when the call itself is unsupported (``AttributeError`` /
``TypeError`` from an older SDK, or a 400 from the platform) or its reply fails to
validate. If the prompt rung still fails after its repair, ``ValidationError`` is
raised: callers decide what a failure means (``draft.py`` records the section as not drafted).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from agentic_reporting.providers import pricing
from agentic_reporting.providers.base import (
    REPAIR_TEMPLATE,
    LLMResponse,
    ProviderUnavailable,
    StructuredMode,
    schema_instruction,
    short_error,
    validate_text,
)

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-4-5"


@dataclass
class _Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    calls: int = 0
    started: float = field(default_factory=time.perf_counter)

    def add(self, usage: Any) -> None:
        self.calls += 1
        if usage is None:
            return

        def g(name: str) -> int:
            return int(getattr(usage, name, 0) or 0)

        self.input_tokens += g("input_tokens")
        self.output_tokens += g("output_tokens")
        self.cache_read_tokens += g("cache_read_input_tokens")
        self.cache_write_tokens += g("cache_creation_input_tokens")


def _text_of(resp: Any) -> str:
    return "".join(
        getattr(b, "text", "") for b in getattr(resp, "content", []) or []
        if getattr(b, "type", "text") == "text"
    ).strip()


def _strict_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema in the strict form structured outputs accept (closed objects).

    Uses the SDK's public ``anthropic.transform_schema`` when present — the same
    transform ``messages.parse`` applies — so rungs 1 and 2 constrain identically.
    """
    raw = schema.model_json_schema()
    try:
        from anthropic import transform_schema
    except ImportError:   # older SDK: send pydantic's schema as-is
        return raw
    return transform_schema(raw)


def _is_unsupported(err: Exception) -> bool:
    """True when a structured rung is not available here (so the next rung should run)."""
    if isinstance(err, AttributeError | TypeError):
        return True
    return getattr(err, "status_code", None) == 400   # anthropic.APIStatusError 400


@dataclass(frozen=True)
class _Request:
    """One ``complete`` call as every rung sends it: the client, the arguments all rungs share,
    the system prompt and whether to cache it, and the usage summed over every API call."""

    client: Any
    base: dict[str, Any]
    system: str
    cache_system: bool
    usage: _Usage

    def system_param(self, extra: str = "") -> Any:
        """The system prompt (plus ``extra``) as the API takes it: a cached block, or text."""
        text = self.system + extra
        if self.cache_system:
            return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]
        return text


class ClaudeMessagesProvider:
    """The Messages-API ladder. Subclasses only choose the client and the default model."""

    name = "claude"
    cost_label = pricing.PRICE_LABEL

    def __init__(self, model: str, client: Any = None) -> None:
        self.model = model
        self._client = client

    # -- client -----------------------------------------------------------------
    def _make_client(self) -> Any:   # pragma: no cover - overridden
        raise NotImplementedError

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._make_client()
        return self._client

    # -- the call -----------------------------------------------------------------
    def complete(
        self,
        *,
        system: str,
        messages: list[dict],
        max_tokens: int,
        schema: type[BaseModel] | None = None,
        cache_system: bool = True,
    ) -> LLMResponse:
        """One reply; with ``schema``, parsed by the first rung of the ladder that works."""
        base = {"model": self.model, "max_tokens": max_tokens, "messages": messages}
        request = _Request(self.client, base, system, cache_system, _Usage())
        if schema is None:
            resp = request.client.messages.create(**base, system=request.system_param())
            request.usage.add(getattr(resp, "usage", None))
            return self._response(_text_of(resp), None, request.usage, "none")
        for rung in (self._native, self._json_schema):
            answer = rung(request, schema)
            if answer is not None:
                return answer
        return self._prompt(request, schema)

    def _native(self, request: _Request, schema: type[BaseModel]) -> LLMResponse | None:
        """Rung 1: messages.parse(output_format=Schema); None when the next rung should run."""
        try:
            resp = request.client.messages.parse(**request.base, system=request.system_param(),
                                                 output_format=schema)
            request.usage.add(getattr(resp, "usage", None))
            parsed = getattr(resp, "parsed_output", None)
            if isinstance(parsed, schema):
                return self._response(_text_of(resp), parsed, request.usage, "native")
        except ValidationError:
            pass
        except Exception as e:
            if not _is_unsupported(e):
                raise
        return None

    def _json_schema(self, request: _Request, schema: type[BaseModel]) -> LLMResponse | None:
        """Rung 2: messages.create(output_config=...); None when the next rung should run."""
        try:
            resp = request.client.messages.create(
                **request.base,
                system=request.system_param(),
                output_config={"format": {"type": "json_schema",
                                          "schema": _strict_schema(schema)}},
            )
            request.usage.add(getattr(resp, "usage", None))
            text = _text_of(resp)
            try:
                return self._response(text, validate_text(schema, text), request.usage, "json_schema")
            except ValidationError:
                pass
        except Exception as e:
            if not _is_unsupported(e):
                raise
        return None

    def _prompt(self, request: _Request, schema: type[BaseModel]) -> LLMResponse:
        """Rung 3: the schema in the system prompt, validated, with one repair round-trip.
        Raises ``ValidationError`` if the repair also fails: the caller's call."""
        prompt_system = request.system_param(schema_instruction(schema))
        resp = request.client.messages.create(**request.base, system=prompt_system)
        request.usage.add(getattr(resp, "usage", None))
        text = _text_of(resp)
        try:
            return self._response(text, validate_text(schema, text), request.usage, "prompt")
        except ValidationError as err:
            repair = [
                *request.base["messages"],
                {"role": "assistant", "content": text or "(empty)"},
                {"role": "user", "content": REPAIR_TEMPLATE.format(error=short_error(err))},
            ]
            resp = request.client.messages.create(**{**request.base, "messages": repair},
                                                  system=prompt_system)
            request.usage.add(getattr(resp, "usage", None))
            text = _text_of(resp)
            return self._response(text, validate_text(schema, text), request.usage, "prompt")

    def _response(
        self, text: str, parsed: Any, usage: _Usage, mode: StructuredMode
    ) -> LLMResponse:
        return LLMResponse(
            text=text,
            parsed=parsed,
            provider=self.name,
            model=self.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            cost_usd=pricing.estimate_cost(
                self.model, usage.input_tokens, usage.output_tokens,
                usage.cache_read_tokens, usage.cache_write_tokens,
            ),
            structured_mode=mode,
            api_calls=max(1, usage.calls),
            latency_ms=int((time.perf_counter() - usage.started) * 1000),
        )


class AnthropicProvider(ClaudeMessagesProvider):
    """Claude on the Anthropic API. Needs ``ANTHROPIC_API_KEY`` (checked on first call)."""

    name = "anthropic"

    def __init__(self, model: str | None = None, client: Any = None) -> None:
        super().__init__(model or DEFAULT_ANTHROPIC_MODEL, client)

    def _make_client(self) -> Any:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ProviderUnavailable(
                "LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set "
                "(or set LLM_PROVIDER=bedrock|ollama)."
            )
        try:
            import anthropic
        except ImportError as e:   # pragma: no cover - depends on extras install
            raise ProviderUnavailable(
                "the anthropic SDK is not installed: pip install -e '.[llm]'"
            ) from e
        return anthropic.Anthropic()
