"""One structured LLM call per section, through the ``providers`` ``Provider`` protocol.

The model sees the section prompt and the query result (columns, rows, and the flat
``facts`` table keyed ``<column>[<row>]``). It must return a ``SectionDraft``: the prose,
plus every number it used with the fact key it came from. The provider's structured-output
ladder (native / json_schema / prompt + one repair round-trip) validates the shape.
``check.py`` then verifies the numbers without trusting the model's citations.

The system prompt is byte-stable (cacheable); everything section-specific is in the user turn.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting.core import prompts, tracing
from agentic_reporting.core.budget import charge, denied

DRAFT_MAX_TOKENS = 700          # floor; a section citing many numbers gets more (draft_max_tokens)
FACTS_MARKER = "QUERY_RESULT_JSON:"
REPAIR_MARKER = "REPAIR:"

DRAFT_PROMPT = prompts.load("report", "draft")


def draft_max_tokens(section: dict[str, Any], query: dict[str, Any]) -> int:
    """Room for the prose and one citation (about 25 tokens) per number the rows offer.
    A fixed 700 cut off a 13-month, two-series trend mid-JSON (found 16 Nov on Gemma)."""
    n = sum(1 for v in query.get("facts", {}).values() if isinstance(v, int | float))
    return min(2400, max(DRAFT_MAX_TOKENS, 300 + 2 * int(section.get("max_words", 120)) + 25 * n))


class NumberRef(BaseModel):
    value: float
    fact_key: str


class SectionDraft(BaseModel):
    text: str = Field(min_length=1)
    numbers_used: list[NumberRef] = Field(default_factory=list)


def user_message(section: dict[str, Any], query: dict[str, Any],
                 unsupported: list[str] | None = None, previous: str | None = None) -> str:
    payload = {"columns": query["columns"], "rows": query["rows"], "facts": query["facts"],
               "truncated": query.get("truncated", False)}
    parts = [
        f"Section: {section['heading']}",
        f"Instruction: {section['prompt']}",
        f"Word limit: {section['max_words']}",
        "",
        FACTS_MARKER,
        json.dumps(payload, default=str),
    ]
    if unsupported:
        parts += [
            "",
            f"{REPAIR_MARKER} your previous draft was rejected by the number checker.",
            f"Previous draft: {previous or ''}",
            f"The checker rejected: {json.dumps(unsupported)}.",
            "Rewrite the section using only numbers from the facts table, or no number at all,",
            "and cite every number you write in numbers_used with its exact fact key.",
        ]
    parts += ["", "Return the JSON object only."]
    return "\n".join(parts)


@dataclass(frozen=True)
class Repair:
    """What a redraft is told: the numbers the checker rejected and the draft it rejected them in."""

    unsupported: list[str] | None = None
    previous: str | None = None


def draft_section(provider: Any, section: dict[str, Any], query: dict[str, Any], budget: dict[str, Any],
                  repair: Repair | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Draft one section (a redraft when ``repair`` names rejected numbers).
    Returns ``(draft_dict, None)`` or ``(None, reason)``.

    Budget exhausted -> no call, ``(None, "budget ...")``. A reply that fails schema
    validation even after the provider's repair round-trip, or a provider that is not
    available here, is recorded as a failure for this section (the run continues and the
    gate shows it). Any other exception (network, 5xx) propagates so the node's
    ``RetryPolicy`` can retry it.
    """
    from agentic_reporting.core.providers.base import ProviderUnavailable

    repair = repair or Repair()
    why = denied(budget)
    if why:
        return None, f"budget exhausted ({why})"
    try:
        with tracing.using(DRAFT_PROMPT):
            resp = provider.complete(
                system=DRAFT_PROMPT.text,
                messages=[{"role": "user",
                           "content": user_message(section, query, repair.unsupported, repair.previous)}],
                max_tokens=draft_max_tokens(section, query),
                schema=SectionDraft,
                cache_system=True,
            )
    except (ValueError, ProviderUnavailable) as e:   # ValidationError is a ValueError
        return None, f"{type(e).__name__}: {str(e)[:160]}"
    charge(budget, resp.cost_usd)
    parsed = resp.parsed
    if not isinstance(parsed, SectionDraft):
        return None, "reply did not parse as a SectionDraft"
    out = parsed.model_dump()
    out["provider"] = f"{resp.provider}/{resp.model}"
    out["structured_mode"] = resp.structured_mode
    return out, None
