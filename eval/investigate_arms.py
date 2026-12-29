"""The arms of the investigation eval that run the product (``eval/investigate_eval.py``).

B = one agent with every tool; C = the planner on every question (the product until 27 Dec 2026);
D = C with every planning decision made by its own code rules (the fixed plan); E = the product:
code measures every split, the planner only when no part stands out (``code_first``). Arm A (the
chat without investigations) has no investigator.
"""

from __future__ import annotations

from typing import Any


class StandardOnlyRefusal(RuntimeError):
    """Raised instead of a planning call in arm D: the code rule takes over (no model call)."""


class StandardOnly:
    """The planner provider with every PLANNING decision refused (the plan, the analyst's cut
    and drill-down picks, the follow-up), so the product's code rules make them. Every other
    call (the writer's summary) goes through unchanged. A refused call costs nothing: it is
    raised before the meter charges anything."""

    REFUSED = ("Plan", "CutPicks", "DrillPicks", "FollowUp", "NoFollowUp")

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.name = getattr(inner, "name", "?")
        self.model = getattr(inner, "model", "?")
        self.refused = 0

    def complete(self, **kw: Any) -> Any:
        schema = kw.get("schema")
        if schema is not None and schema.__name__ in self.REFUSED:
            self.refused += 1
            raise StandardOnlyRefusal(f"arm D: {schema.__name__} is made by the code rule")
        return self.inner.complete(**kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def investigator_for(env: Any, arm: str) -> Any:
    from agentic_reporting.agents.investigation.investigator import Investigator
    from eval.investigate_single_agent import SingleAgent
    if arm == "A":
        return None
    if arm == "B":
        return SingleAgent(env.db, env.planner, docs=env.docs, forecasts=env.forecasts,
                           graph=env.graph, client=env.agent_client)
    planner = StandardOnly(env.planner) if arm == "D" else env.planner
    return Investigator(env.db, planner, docs=env.docs, forecasts=env.forecasts, graph=env.graph,
                        store=None, planner_mode="when_needed" if arm == "E" else "always")
