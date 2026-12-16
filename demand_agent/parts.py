"""Typed parts in and out of A2A messages: the contract's Pydantic models as protobuf data parts.

Every data part that enters or leaves the agent passes through here, and every one is
validated against a model in ``contracts.py`` (``extra="forbid"``). A data part is a
``google.protobuf.Value``: numbers come back as doubles, which Pydantic accepts for the
contract's integer fields (``version`` 1.0 is 1). Keys are camelCase on the wire and
snake_case in the models; ``contracts.to_wire`` and ``from_wire`` convert, here only.

Where things go on a task:

* the request: the first message, one data part (``ReviewRequest``);
* a refusal: the REJECTED status message, one data part (``Refusal``);
* the verdict: one artifact named ``forecast-review``, one data part (``ReviewVerdict``);
* progress and outcomes: the status message, one plain-text part written by code.
"""

from __future__ import annotations

import uuid
from typing import Any

from a2a.types import Artifact, Message, Part, Role, Task
from google.protobuf.json_format import MessageToDict, ParseDict
from google.protobuf.struct_pb2 import Value
from pydantic import BaseModel, ValidationError

from demand_agent.contracts import ReviewVerdict, from_wire, to_wire

JSON = "application/json"
ARTIFACT = "forecast-review"          # the one artifact of a review: id and name


def data_part(model: BaseModel) -> Part:
    return Part(data=ParseDict(to_wire(model.model_dump(mode="json")), Value()), media_type=JSON)


def single_data(message: Message | None) -> dict[str, Any] | None:
    """The message's one data part as a dict, or None if it is not exactly one JSON object.

    A request carries one typed part and nothing else: a second part, a text part or a data
    part that is not an object is refused, so no free text can ride along with a request."""
    if message is None or len(message.parts) != 1 or not message.parts[0].HasField("data"):
        return None
    value = MessageToDict(message.parts[0].data)
    return value if isinstance(value, dict) else None


def parse(model: type[BaseModel], message: Message | None) -> BaseModel | None:
    """The message's one data part validated as ``model``, or None."""
    data = single_data(message)
    if data is None:
        return None
    try:
        return model.model_validate(from_wire(data))
    except (ValidationError, ValueError):     # not the shape, or one field named twice
        return None


def agent_message(task_id: str, context_id: str, *, text: str | None = None,
                  data: BaseModel | None = None) -> Message:
    parts = [Part(text=text)] if text is not None else [data_part(data)]  # type: ignore[arg-type]
    return Message(role=Role.ROLE_AGENT, message_id=str(uuid.uuid4()), task_id=task_id,
                   context_id=context_id, parts=parts)


def verdict_artifact(verdict: ReviewVerdict) -> Artifact:
    return Artifact(artifact_id=ARTIFACT, name=ARTIFACT, parts=[data_part(verdict)])


def verdict_of(task: Task) -> ReviewVerdict | None:
    """The review's verdict from its artifact, validated; None before INPUT_REQUIRED."""
    for art in task.artifacts:
        if art.artifact_id == ARTIFACT and len(art.parts) == 1 and art.parts[0].HasField("data"):
            return ReviewVerdict.model_validate(from_wire(MessageToDict(art.parts[0].data)))
    return None


def metadata(task: Task) -> dict[str, Any]:
    return MessageToDict(task.metadata) if task.HasField("metadata") else {}
