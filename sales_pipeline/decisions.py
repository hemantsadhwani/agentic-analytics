"""What a person decided, kept with its time, its reason and every decision before it.

A decision is about one of three things:

    a file      ``withdrawn``: left out of every next version, the copy stays in raw;
                ``accepted``: looked at and true. Its unusual values load, its extra columns at the end
                are ignored, and its rows replace earlier rows with the same id;
    a version   ``accepted``: a change of the totals the switch had refused is right;
    the rules   ``withdrawn``: no run may publish with this release's code (``roll_back`` writes this).

``undecided`` takes a decision back.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sales_pipeline.storage import Store, get_json, json_line

DECISIONS = "ops/decisions/"
DECISION_KINDS = ("withdrawn", "accepted", "undecided")
VERSIONS = "ops/versions/"          # one record for each version a run planned: files, decisions, rules
_FILES = "ops/raw_files/"


class UnknownTarget(ValueError):
    """Nothing here has this name, so the decision would silently do nothing."""


def _check_target(store: Store, target: str, decision: str) -> None:
    if store.exists(f"{VERSIONS}{target}.json"):
        if decision == "withdrawn":
            raise UnknownTarget(f"{target} is a version: withdraw its file, or roll back")
        return
    landed = get_json(store, f"{_FILES}{target}.json") or {}
    is_file = target == f"{landed.get('source_table')}-{landed.get('sha256')}"
    if not is_file and not store.exists(f"{DECISIONS}{target}.json"):
        raise UnknownTarget(f"no file and no version is called {target!r}")


def decide(store: Store, target: str, decision: str, reason: str = "") -> dict[str, Any]:
    """Keep a person's decision about a file (its id) or a version."""
    _check_target(store, target, decision)
    return write_decision(store, target, decision, reason)


def write_decision(store: Store, target: str, decision: str, reason: str) -> dict[str, Any]:
    """Write the decision over the one before, which moves into its history."""
    if decision not in DECISION_KINDS:
        raise ValueError(f"unknown decision {decision!r}; one of {', '.join(DECISION_KINDS)}")
    key = f"{DECISIONS}{target}.json"
    data, tag = store.read_tagged(key)
    before = json.loads(data) if data else {}
    history = before.pop("history", [])
    record = {"target": target, "decision": decision, "reason": reason,
              "decided_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
              "history": [*history, before] if before else []}
    if not store.swap(key, json_line(record), tag):
        raise RuntimeError(f"somebody decided about {target} at the same moment; look at it and try again")
    return record


def decisions(store: Store) -> dict[str, str]:
    """Target -> decision, for every decision on record."""
    records = [get_json(store, key) or {} for key in store.keys(DECISIONS)]
    return {r["target"]: r["decision"] for r in records if "target" in r}


def targets(store: Store, decision: str) -> set[str]:
    """Everything with this decision now."""
    return {target for target, made in decisions(store).items() if made == decision}
