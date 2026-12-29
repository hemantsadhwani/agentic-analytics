"""Report generation as a LangGraph ``StateGraph``: checkpointed, repair-once, human-gated.

    START → load → query_all → fetch → draft ⟲ (one section per step) → check

    check ─┬→ repair → check                    (unsupported numbers and repairs_left > 0)
           └→ gate ─┬→ render → publish → END   (approve / --no-gate)
                    └→ reject → END

* ``load`` validates the YAML spec (single-SELECT SQL only), hashes its bytes (the spec
  version) and fixes ``generated_at``. For a report skill (``skill=...``, ADR-0017) it loads
  the skill folder instead: the same ``ReportSpec``, the skill's version (a hash of every file
  in the folder) and its extra checks. Either way the result is kept in the checkpoint, so a
  resumed run uses what was loaded at the start, even if the files changed since.
* ``query_all`` runs every section's SQL against a read-only SQLite URI.
* ``fetch`` calls the forecast tool of every section that has a ``source`` instead of SQL
  (ADR-0013). Its table becomes the same columns, rows and facts a query gives. A refusal or
  a server failure marks that one section "forecast unavailable"; it is not drafted, and the
  rest of the report goes on.
* ``draft`` makes one structured provider call for the next undrafted section and loops.
  One section per super-step means each finished section is checkpointed: a crash on
  section 3 resumes at section 3, not at section 1.
* ``check`` is deterministic: every number in the text must match one of that section's facts.
  Then a skill's own rules run (``skill_checks.py``); their problems join the same list.
* ``repair`` re-drafts only the failing sections, once, with the unsupported list in the prompt.
* ``gate`` calls ``interrupt()`` with a preview, who started the run, and whatever is still
  unsupported; nothing is written until an approver resumes it through
  ``approval.decide`` (the only door, ADR-0024). ``no_gate=True`` skips the pause and
  auto-publishes; anything still unsupported is published as ``[unverified]``.
* ``render`` replaces any number still unsupported with ``[unverified]`` and records it;
  ``publish`` writes ``reports/<skill or spec>/<thread>.md`` and the same report as a
  self-contained ``.html`` page (tiles, charts, tables) through the blob store (a local
  folder or S3), and one ``audit`` row on the state store.
* ``reject`` writes one ``audit`` row with ``decision="rejected"`` and no file.
* When a person decided (not ``--no-gate``), ``publish`` and ``reject`` also write one
  ``gate_review`` record: per section, the draft, the published text, and any edit with its
  reason (``reviews.py``, ADR-0027). An approver's edit arrives with the answer; the gate
  re-checks the edited text with the same checker before it replaces the draft.

State is plain JSON, so any checkpointer round-trips it. The provider, the state store and
the blob store are not checkpointed: nodes open them from the URLs in the state
(``state_store``, ``blob_store``) unless objects are injected into ``build_graph`` (tests).

With tracing on (``tracing``, ADR-0037), every node but the gate is a span and ``check`` is a
``guardrail`` span. The gate is left out: its ``interrupt()`` ends the process step, and the
run's root span records whether the report paused, published or was rejected.
"""

from agentic_reporting.agents.report.graph.build import build_graph, config
from agentic_reporting.agents.report.graph.problems import (
    citation_problems_by_section,
    skill_problems_by_section,
    unsupported_by_section,
    warnings_by_section,
)
from agentic_reporting.agents.report.graph.publishing import (
    preview_key,
    publish_node,
    report_key,
    write_preview,
)
from agentic_reporting.agents.report.graph.state import ReportRequest, check_thread, initial_state
from agentic_reporting.agents.report.graph.writing import recheck_text

__all__ = [
    "ReportRequest", "build_graph", "check_thread", "citation_problems_by_section", "config",
    "initial_state", "preview_key", "publish_node", "recheck_text", "report_key",
    "skill_problems_by_section", "unsupported_by_section", "warnings_by_section", "write_preview",
]
