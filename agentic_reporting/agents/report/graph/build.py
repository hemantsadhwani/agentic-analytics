"""The graph itself: its nodes, its edges and the choices between them."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from agentic_reporting.agents.report.graph.gate import gate_node
from agentic_reporting.agents.report.graph.problems import failing_by_section
from agentic_reporting.agents.report.graph.publishing import publish_node, reject_node, render_node
from agentic_reporting.agents.report.graph.state import ReportState
from agentic_reporting.agents.report.graph.trace_summaries import (
    check_summary,
    draft_summary,
    fetch_summary,
    publish_summary,
    query_summary,
    render_summary,
    repair_summary,
)
from agentic_reporting.agents.report.graph.writing import (
    check_node,
    draft_node,
    fetch_node,
    load_node,
    query_all_node,
    repair_node,
)
from agentic_reporting.core import tracing
from agentic_reporting.core.blobs import BlobStore
from agentic_reporting.core.store import StateStore


def route_after_draft(state: ReportState) -> str:
    """Draft the next section, or check when all are drafted."""
    return "draft" if state.get("cursor", 0) < len(state["spec"]["sections"]) else "check"


def route_after_check(state: ReportState) -> str:
    """Repair while a section fails and a repair is left; else the gate."""
    if failing_by_section(state) and state.get("repairs_left", 0) > 0:
        return "repair"
    return "gate"


def route_after_gate(state: ReportState) -> str:
    """Reject or render, as the person decided."""
    return "reject" if state.get("approval") == "rejected" else "render"


# Transient provider errors (connection resets, SDK API errors) are retried; LangGraph's
# default retry_on skips ValueError / RuntimeError / OSError-style failures, and
# draft_section turns schema failures into a recorded section failure instead of raising.
DRAFT_RETRY = RetryPolicy(max_attempts=3, initial_interval=0.5)


def _add_nodes(g: StateGraph, provider: Any, store: StateStore | None, blobs: BlobStore | None) -> None:
    """The ten steps. Every step but the gate is a span in the trace."""
    def draft(state: ReportState) -> dict[str, Any]:
        return draft_node(state, provider)

    def repair(state: ReportState) -> dict[str, Any]:
        return repair_node(state, provider)

    def publish(state: ReportState) -> dict[str, Any]:
        return publish_node(state, store, blobs)

    def reject(state: ReportState) -> dict[str, Any]:
        return reject_node(state, store)

    t = tracing.traced_node
    g.add_node("load", t("load", load_node))
    g.add_node("query_all", t("query_all", query_all_node, as_type="tool", summary=query_summary))
    g.add_node("fetch", t("fetch", fetch_node, as_type="tool", summary=fetch_summary))
    g.add_node("draft", t("draft", draft, as_type="chain", summary=draft_summary),
               retry_policy=DRAFT_RETRY)
    g.add_node("check", t("check", check_node, as_type="guardrail", summary=check_summary))
    g.add_node("repair", t("repair", repair, as_type="chain", summary=repair_summary),
               retry_policy=DRAFT_RETRY)
    g.add_node("gate", gate_node)
    g.add_node("render", t("render", render_node, summary=render_summary))
    g.add_node("publish", t("publish", publish, summary=publish_summary))
    g.add_node("reject", t("reject", reject))


def _add_edges(g: StateGraph) -> None:
    """Which step follows which: the picture at the top of the package."""
    g.add_edge(START, "load")
    g.add_edge("load", "query_all")
    g.add_edge("query_all", "fetch")
    g.add_edge("fetch", "draft")
    g.add_conditional_edges("draft", route_after_draft, ["draft", "check"])
    g.add_conditional_edges("check", route_after_check, ["repair", "gate"])
    g.add_edge("repair", "check")
    g.add_conditional_edges("gate", route_after_gate, ["render", "reject"])
    g.add_edge("render", "publish")
    g.add_edge("publish", END)
    g.add_edge("reject", END)


def build_graph(checkpointer=None, provider: Any = None, store: StateStore | None = None,
                blobs: BlobStore | None = None):
    """Compile the report graph. ``checkpointer=None`` uses an in-memory saver (the gate's
    ``interrupt()`` needs one). ``provider`` injects a provider into draft/repair (tests).
    ``store`` / ``blobs`` inject the state store and the blob store; without them each run
    opens the ones its state names."""
    if checkpointer is None:
        from langgraph.checkpoint.memory import InMemorySaver
        checkpointer = InMemorySaver()
    g = StateGraph(ReportState)
    _add_nodes(g, tracing.wrap(provider), store, blobs)
    _add_edges(g)
    return g.compile(checkpointer=checkpointer)


def config(thread: str) -> dict[str, Any]:
    """Run config for a thread. The draft loop is one step per section, so set an explicit
    recursion limit well above any reasonable section count. Explicit, because the library
    default changed across the pinned range (25 in early langgraph 1.0, 10,000+ from 1.1)."""
    return {"configurable": {"thread_id": thread}, "recursion_limit": 200}
