"""The AG-UI protocol's own event types and encoder (ADR-0031), pinned in the [api] extra.

An image built without the package still starts: every name here is None, the two AG-UI routes
answer 503, and nothing else changes."""

from __future__ import annotations

try:
    from ag_ui.core import (
        RunAgentInput,
        RunErrorEvent,
        RunFinishedEvent,
        RunStartedEvent,
        StateSnapshotEvent,
        StepFinishedEvent,
        StepStartedEvent,
        SubagentErrorEvent,
        SubagentFinishedEvent,
        SubagentStartedEvent,
    )
    from ag_ui.encoder import EventEncoder
except ImportError:
    RunAgentInput = EventEncoder = StateSnapshotEvent = None
    RunStartedEvent = RunFinishedEvent = RunErrorEvent = None
    StepStartedEvent = StepFinishedEvent = None
    SubagentStartedEvent = SubagentFinishedEvent = SubagentErrorEvent = None

__all__ = [
    "EventEncoder", "RunAgentInput", "RunErrorEvent", "RunFinishedEvent", "RunStartedEvent",
    "StateSnapshotEvent", "StepFinishedEvent", "StepStartedEvent", "SubagentErrorEvent",
    "SubagentFinishedEvent", "SubagentStartedEvent",
]
