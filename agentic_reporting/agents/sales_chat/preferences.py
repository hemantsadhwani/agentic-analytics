"""One preference: a default scope, added to a question that names none (ADR-0022).

    "set my default territory to Germany"     → saved: sales territory region = Germany
    "How many units were sold in 2013?"       → "How many units were sold in 2013, for Germany?"
    "clear my default"                        → removed

A country manager asks about one country all day. Typing it every time is tedious, and
forgetting it once gives the whole company's number. So a user may save **at most one value
per entity column**. It is added to a question that names no value of that column, as visible
text (", for Germany"), and the user is told each time. A question that names any value of
that column is not touched. The rewritten question is parsed again (the same re-check as a
follow-up): if it does not hold exactly the old slots plus the default, nothing is added.

There is deliberately no "ignore my default just this once": clear it, ask, set it again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.followup import add_before_end, parse
from agentic_reporting.data.schema_graph import tokens
from agentic_reporting.data.values import norm

PREF = "pref"
DEFAULT_SCOPE = "default_scope"
SET_RE = re.compile(r"^\s*(?:please\s+)?(?:set\s+)?my\s+default(?:\s+(?P<what>[a-z][a-z ]*?))?"
                    r"\s+(?:to|is|=|as)\s+(?P<value>.+?)\s*[.!]?\s*$", re.I)
CLEAR_RE = re.compile(r"^\s*(?:clear|remove|delete|reset)\s+my\s+default"
                      r"(?:\s+(?P<what>[a-z][a-z ]*?))?\s*[.!]?\s*$", re.I)


def parse_command(message: str) -> tuple[str, str, str] | None:
    """("set", what, value) or ("clear", what, "") or None. ``what`` may be ""."""
    if m := CLEAR_RE.match(message):
        return "clear", (m.group("what") or "").strip(), ""
    if m := SET_RE.match(message):
        return "set", (m.group("what") or "").strip(), m.group("value").strip().strip("\"'")
    return None


def scope(store: Any, owner: str) -> dict[str, dict[str, str]]:
    """{column: {"value", "label"}} for this user; {} if none."""
    body = store.get(owner, PREF, DEFAULT_SCOPE)
    return dict((body or {}).get("scope", {}))


def _fits(what: str, label: str, alternatives: list[str]) -> bool:
    """"territory" fits "sales territory region"; "product" does not."""
    want = set(tokens(what))
    return not want or bool(want & set(tokens(" ".join([label, *alternatives]))))


@dataclass(frozen=True)
class DefaultChoice:
    """What "set my default <what> to <value>" asks for; ``what`` may be "" (any column)."""

    what: str
    value: str


def set_default(store: Any, owner: str, choice: DefaultChoice, idx: Any, at: str) -> tuple[bool, str]:
    """Save ``choice.value`` as the user's default for its column, if it is exactly one known
    value of a column ``choice.what`` fits. Returns (saved, the sentence to show the user)."""
    what, value = choice.what, choice.value
    ms = idx.match(value)
    if not (len(ms) == 1 and ms[0].start == 0 and ms[0].end == len(norm(value))):
        close = "; ".join(f"{s['value']} ({s['label']})" for s in idx.suggest(value, n=3))
        return False, (f"'{value}' is not exactly one known value, so I did not save it."
                       + (f" Closest: {close}." if close else ""))
    m = ms[0]
    if what and not _fits(what, m.label, m.alternatives):
        return False, f"{m.value} is a {m.label}, not a {what}. Nothing was saved."
    sc = scope(store, owner)
    sc[m.column] = {"value": m.value, "label": m.label}
    store.put(owner, PREF, DEFAULT_SCOPE, {"scope": sc, "updated_at": at})
    return True, (f"Saved. Your default scope is now {m.label} = {m.value}. I add it to a "
                  f"question that names no {m.label}, and I say so each time. Say 'clear my "
                  "default' to remove it.")


def clear_default(store: Any, owner: str, what: str, at: str) -> str:
    sc = scope(store, owner)
    if not sc:
        return "You have no default scope."
    keep = {c: v for c, v in sc.items() if what and not _fits(what, v["label"], [])}
    if len(keep) == len(sc):
        return f"Your default scope has no {what}."
    if keep:
        store.put(owner, PREF, DEFAULT_SCOPE, {"scope": keep, "updated_at": at})
    else:
        store.delete(owner, PREF, DEFAULT_SCOPE)
    gone = ", ".join(f"{v['label']} = {v['value']}" for c, v in sc.items() if c not in keep)
    return f"Cleared your default scope: {gone}."


def apply_default(question: str, sc: dict[str, dict[str, str]], g: Any, idx: Any,
                  metric: str | None = None) -> tuple[str, list[str], list[str]]:
    """Add each default the question does not already cover. Returns (text, rewrites, ids)."""
    if not sc:
        return question, [], []
    notes, used = [], []
    for column, v in sc.items():
        qs = parse(question, g, idx, metric)
        if qs is None:
            break
        if any(m.column == column for m in qs.values):
            continue                  # the question names this column: never touched
        new = add_before_end(question, f", for {v['value']}")
        ns = parse(new, g, idx, metric)
        want = list(qs.key())
        want[0] = sorted([*want[0], (column, v["value"])])
        label = v["label"][:1].upper() + v["label"][1:]
        if ns is not None and list(ns.key()) == want:
            question = new
            notes.append(f"Used your default scope: {label} = {v['value']} (say 'clear my "
                         "default' to remove it)")
            used.append(f"pref:{DEFAULT_SCOPE}")
        else:
            notes.append(f"Did not add your default scope ({label} = {v['value']}): the "
                         "question did not read back correctly with it.")
    return question, notes, used
