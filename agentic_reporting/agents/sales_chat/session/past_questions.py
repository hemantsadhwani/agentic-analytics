""""You asked before": a person's own answered questions, offered when a new one is not understood."""

from __future__ import annotations

import hashlib
from typing import Any

from agentic_reporting.agents.sales_chat.session.conversations import expiry
from agentic_reporting.agents.sales_chat.session.records import Deps

ASKED = "asked"               # past answered questions, for "you asked before"
ASKED_MIN_SIMILARITY = 0.6    # chosen for the fake embedder; no real model measured
ASKED_MAX = 2


def _norm_q(q: str) -> str:
    return " ".join(q.lower().split())


def remember_asked(deps: Deps, owner: str, question: str, at: str) -> None:
    """Keep an answered standalone question for "you asked before" (repeats overwrite)."""
    vec = deps.embedder.embed([question], kind="query")[0]
    key = hashlib.sha256(_norm_q(question).encode("utf-8")).hexdigest()
    body = {"question": question, "at": at, "embedding": vec}
    deps.store.put(owner, ASKED, key, body, expiry(deps.clock()))


def asked_before(deps: Deps, owner: str, message: str) -> list[dict[str, Any]]:
    """Up to two of the caller's OWN past questions close to the message, as options."""
    vec = deps.embedder.embed([message], kind="query")[0]
    hits = deps.store.nearest(owner, ASKED, vec, k=ASKED_MAX)
    return [{"label": f"You asked before: {b['question']}", "rephrase": b["question"]}
            for _, b, sim in hits
            if sim >= ASKED_MIN_SIMILARITY and _norm_q(b["question"]) != _norm_q(message)]
