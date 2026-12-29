"""Rule 2a: the user picks one of the options the last answer offered."""

from __future__ import annotations

import re
from typing import Any

from agentic_reporting.agents.sales_chat.followup.slots import WORD_RE
from agentic_reporting.data.schema_graph import stem, tokens

# Words a slot-change follow-up may hold besides its value or time phrase. "not", "except",
# "without", "by" are NOT here: "and not France?" must never become "for France".
FILLER = frozenset([
    "and", "also", "then", "now", "instead", "plus", "what", "about", "how", "for", "in", "on",
    "of", "at", "to", "the", "a", "an", "same", "only", "just", "please", "show", "me", "tell",
    "give", "vs", "versus", "with", "was", "were", "is", "are", "it", "that", "those", "them",
    "again", "too", "but", "one", "option", "many", "much", "did", "do", "does", "there",
])
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "1st": 1, "2nd": 2,
             "3rd": 3, "4th": 4, "5th": 5}
_NUMBER_RE = re.compile(r"^(?:option|number|no|#)?\s*(\d{1,2})$")
_ORDINAL_RE = re.compile(r"^(?:the\s+)?(" + "|".join(_ORDINALS) + r")(?:\s+(?:one|option))?$")


def option_words(o: dict[str, Any], g: Any) -> set[str]:
    """The word stems that can name this option: its label, and its metric's name and synonyms."""
    words = set(tokens(o["label"]))
    if "usd" in words:
        words.add("dollar")
    if o.get("metric") and f"metric:{o['metric']}" in g:
        d = g.nodes[f"metric:{o['metric']}"]
        for phrase in [d["name"].replace("_", " "), d["label"], *d["synonyms"]]:
            words |= set(tokens(phrase))
    return words


def pick_option(message: str, options: list[dict[str, Any]], g: Any) -> int | None:
    """Rule 2a: the index of the option the message picks, or None."""
    s = " ".join(WORD_RE.findall(message.lower()))
    if not s or not options:
        return None
    n = None
    if m := _NUMBER_RE.match(s):
        n = int(m.group(1))
    elif m := _ORDINAL_RE.match(s):
        n = _ORDINALS[m.group(1)]
    if n is not None:
        return n - 1 if 1 <= n <= len(options) else None
    labels = [" ".join(WORD_RE.findall(o["label"].lower())) for o in options]
    if labels.count(s) == 1:
        return labels.index(s)
    said = set(tokens(s)) - {stem(w) for w in FILLER}
    if not said:
        return None
    words = [option_words(o, g) for o in options]
    fits = [i for i, w in enumerate(words) if said <= w]
    if len(fits) != 1:
        return None
    others = set().union(*(w for i, w in enumerate(words) if i != fits[0]))
    return fits[0] if said - others else None
