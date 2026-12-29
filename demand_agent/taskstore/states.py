"""What may happen to a task: its states, which may follow which, and a task as text."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from a2a.types import Task, TaskState
from google.protobuf.json_format import MessageToJson, Parse

S = TaskState
TERMINAL = frozenset({S.TASK_STATE_COMPLETED, S.TASK_STATE_CANCELED, S.TASK_STATE_FAILED,
                      S.TASK_STATE_REJECTED})
# Only the worker moves a task out of these two. Its function lives 600 s at most
# (infra/modules/app/demand.tf), so after STALE_SECONDS without a write nobody is working on it.
UNATTENDED = frozenset({"TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"})
STALE_SECONDS = 15 * 60
STALLED = ("The review stopped before it finished. Nothing was changed; ask for it again.")
REPLACED = "Replaced by a newer review of the same series and month."
WAITING = "TASK_STATE_INPUT_REQUIRED"
_RANK = {S.TASK_STATE_SUBMITTED: 1, S.TASK_STATE_WORKING: 2, S.TASK_STATE_INPUT_REQUIRED: 3}


def may_move(old: int, new: int) -> bool:
    """Forward only: a finished task is final; a live one may stay, move on, or finish."""
    if old in TERMINAL:
        return False
    if new in TERMINAL:
        return True
    return new in _RANK and _RANK[new] >= _RANK.get(old, 0)


def name(state: int) -> str:
    """The state's own name, such as ``TASK_STATE_WORKING``."""
    return S.Name(state)


def task_to_json(task: Task) -> str:
    """The task as JSON text, in the wire's own shape."""
    return MessageToJson(task, indent=None)      # camelCase field names, as on the wire


def task_from_json(text: str) -> Task:
    """The task a JSON text holds."""
    return Parse(text, Task())


def stamp(at: float) -> str:
    """Fixed-width UTC time, so text order is time order (the index sort key)."""
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def message_key(message_id: str) -> str:
    """A message id is any string the caller chose: hashed, it is a safe, short key."""
    return hashlib.sha256(message_id.encode("utf-8")).hexdigest()
