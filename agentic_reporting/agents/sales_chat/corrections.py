"""Does this message correct the last answer? Code only.

    "What was the margin in Germany in 2013?"             answered with total sales
    "No, I meant total gross margin in Germany in 2013"   a correction
    "No discount this time, ..."                          a question like any other

``signals.keep_correction`` keeps it as feedback about the last answer (ADR-0056).
"""

from __future__ import annotations

import re

# "No, ..." with its comma, or "I meant ...". Not "No discount this time, ...".
_CORRECTION = re.compile(r"^\W*(?:(?:no|nope|wrong)\s*[,.;:!-]|(?:no\s+)?i\s+(?:meant|mean)\b|not\s+that\b|"
                         r"(?:no\s+)?that(?:['’]?s|\s+is)\s+(?:wrong|not)\b)", re.IGNORECASE)


def is_correction(message: str) -> bool:
    """True when the person says that the last answer was not what they asked for."""
    return _CORRECTION.match(message) is not None
