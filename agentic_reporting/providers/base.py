"""The provider contract and the helpers every provider shares."""

from __future__ import annotations

import json
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field, ValidationError

StructuredMode = Literal["native", "json_schema", "prompt", "none"]

REPAIR_TEMPLATE = (
    "Your previous reply was not valid JSON for this schema: {error}. "
    "Reply with only the JSON."
)


class LLMResponse(BaseModel):
    """What every provider returns. ``parsed`` is set iff a schema was requested."""

    text: str
    parsed: Any | None = None
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float
    structured_mode: StructuredMode
    # Phase 1 of the question-reader build (ADR-0032): wall time of the whole ``complete``
    # (every round trip, the repair included) and how many model calls it made. Offline
    # providers leave the defaults.
    latency_ms: int = 0
    api_calls: int = 1


@runtime_checkable
class Provider(Protocol):
    name: str
    model: str

    def complete(
        self,
        *,
        system: str,
        messages: list[dict],
        max_tokens: int,
        schema: type[BaseModel] | None = None,
        cache_system: bool = True,
    ) -> LLMResponse: ...


class ProviderUnavailable(RuntimeError):
    """The provider cannot run here (no credentials, SDK missing, server unreachable)."""


def extract_json(text: str) -> str:
    """Best-effort: strip a code fence / preamble and return the outermost ``{...}``.

    Only used on the prompt-mode path, where the model was *asked* for JSON but not
    constrained to it. Returns the input unchanged if no object is found, so the
    schema validator produces the error message the repair round-trip quotes.
    """
    candidate = text.strip()
    if "```" in candidate:
        for part in candidate.split("```"):
            cleaned = part.strip()
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()
            if cleaned.startswith("{"):
                candidate = cleaned
                break
    start, end = candidate.find("{"), candidate.rfind("}")
    if start == -1 or end == -1 or end < start:
        return candidate
    return candidate[start:end + 1]


def validate_text(schema: type[BaseModel], text: str) -> BaseModel:
    """Validate a model reply against ``schema``; raises ``ValidationError``."""
    return schema.model_validate_json(extract_json(text))


def schema_instruction(schema: type[BaseModel]) -> str:
    """The suffix appended to the system prompt when the provider can't constrain output."""
    return (
        "\n\nRespond with ONLY a JSON object (no prose, no code fences) that validates "
        "against this JSON schema:\n" + json.dumps(schema.model_json_schema())
    )


def short_error(err: ValidationError) -> str:
    """A compact error string for the repair prompt (the full one can be very long)."""
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '<root>'}: {e['msg']}"
        for e in err.errors()[:5]
    )


# --- picking a tool (the chatbot's forecast route, ADR-0018) ------------------------------

TOOLS_MARKER = "TOOLS_JSON:"


class ToolPick(BaseModel):
    """What a model returns when it picks a tool: the name and the arguments."""

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolChoice(BaseModel):
    """The picked tool, which path picked it, and what the pick cost.

    ``path``: ``native`` (the provider's own tool calling), ``structured`` (the tool list in
    the prompt, the reply validated as a ``ToolPick``) or ``fake`` (the offline picker,
    through the structured path). ``tool`` is None only when a native call returned no tool
    use; ``pick_tool`` then falls back to the structured path."""

    tool: str | None
    arguments: dict[str, Any] = Field(default_factory=dict)
    path: Literal["native", "structured", "fake"]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


def tools_message(messages: list[dict], tools: list[dict[str, Any]]) -> list[dict]:
    """The structured path: the tool list goes into the last user turn, as one JSON line."""
    listing = [{"name": t["name"], "description": t["description"],
                "input_schema": t["input_schema"]} for t in tools]
    last = dict(messages[-1])
    last["content"] = f"{last.get('content', '')}\n\n{TOOLS_MARKER}\n{json.dumps(listing)}"
    return [*messages[:-1], last]


def pick_tool(provider: Any, *, system: str, messages: list[dict],
              tools: list[dict[str, Any]], max_tokens: int) -> ToolChoice:
    """One tool pick. Native tool calling if the provider has its own ``pick_tool``;
    otherwise (or if the native call gave no tool use) ``complete(schema=ToolPick)``.

    The result is only a proposal: the caller checks the tool and every argument
    (``forecast_chat.check_pick``) before anything is called."""
    spent = (0, 0, 0.0)
    native = getattr(provider, "pick_tool", None)
    if callable(native):
        got = native(system=system, messages=messages, tools=tools, max_tokens=max_tokens)
        if got.tool is not None:
            return got
        spent = (got.input_tokens, got.output_tokens, got.cost_usd)
    resp = provider.complete(system=system, messages=tools_message(messages, tools),
                             max_tokens=max_tokens, schema=ToolPick)
    pick = resp.parsed if isinstance(resp.parsed, ToolPick) else ToolPick.model_validate_json(
        extract_json(resp.text))
    return ToolChoice(tool=pick.tool, arguments=pick.arguments,
                      path="fake" if resp.provider == "fake" else "structured",
                      provider=resp.provider, model=resp.model,
                      input_tokens=spent[0] + resp.input_tokens,
                      output_tokens=spent[1] + resp.output_tokens,
                      cost_usd=spent[2] + resp.cost_usd)
