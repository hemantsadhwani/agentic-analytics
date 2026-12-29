"""Does this message correct the last answer, and what did the person mean? Code only.

    "What was the margin in Germany in 2013?"             answered with metric:total_sales
    "No, I meant total gross margin in Germany in 2013"   → metric:total_gross_margin

A correction is only believed when the person says so AND names one other thing the product knows. "No, I
meant my boss wants this" and "no, that is wrong" may be about anything, so they name nothing. "No discount
this time" is no correction at all.

This was one part of the learning loop (ADR-0046). The loop is gone; nothing calls this module yet.
"""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting.agents.sales_chat import followup

# "No, ..." with its comma, or "I meant ...". Not "No discount this time, ...".
_CORRECTION = re.compile(r"^\W*(?:(?:no|nope|wrong)\s*[,.;:!-]|(?:no\s+)?i\s+(?:meant|mean)\b|not\s+that\b|"
                         r"(?:no\s+)?that(?:['’]?s|\s+is)\s+(?:wrong|not)\b)", re.IGNORECASE)


def metric_id(name: str) -> str:
    return f"metric:{name}"


def value_id(column: str, value: str) -> str:
    return f"value:{column}={value}"


def is_correction(message: str) -> bool:
    return _CORRECTION.match(message) is not None


def _names(slots: followup.Slots) -> set[str]:
    return {value_id(match.column, match.value) for match in slots.values}


def corrected_to(message: str, read_as: str, schema: Any, index: Any) -> str | None:
    """What "no, I meant ..." points to, of the same kind as ``read_as`` (the target the answer used);
    None when the message says only that the reading was wrong. ``chat.knowledge`` gives ``schema`` and
    ``index``."""
    slots = followup.parse(message, schema, index)
    if slots is None:
        return None
    if read_as.startswith("metric:"):
        found = {metric_id(slots.metric)} if slots.metric else set()
    else:
        found = _names(slots)
    found.discard(read_as)
    return found.pop() if len(found) == 1 else None
