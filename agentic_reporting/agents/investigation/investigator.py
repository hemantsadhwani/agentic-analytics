"""The investigator: what the chat calls for a "why" question, when it is asked with
``chat.ask(q, db, sql_p, ans_p, options=AskOptions(investigator=...))``.

    inv = Investigator(db, planner=get_provider("bedrock-converse", "deepseek.v3.2"),
                       docs=documents, forecasts=forecasts, graph=None, store=store)
    answer = inv(question, g, idx, lr, metric=None)     # ChatAnswer, or None: not for me

``None`` means the gate said no and the chat goes on exactly as without an investigator. A
clarify or refused answer comes from the gate (target, tie, no period, out of range). Over the
daily investigation cap (``admit``), the product's normal ``limited`` answer. Otherwise the
graph runs and the answer carries route ``investigate`` and the whole ``WireInvestigation``.

Wiring (``investigator_for``) is done by the three apps (``demo_api.Demo``,
``cloud_api.CloudApp``, ``web_api.Web``) only when ``INVESTIGATE_ENABLED=1`` and the request
carries the internal flag ``"investigate": True``, which only the two AG-UI routes set.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agentic_reporting.agents.investigation import record
from agentic_reporting.agents.investigation.gate import Gate, Reading, decide
from agentic_reporting.core import progress

DEFAULT_PLANNER_MODEL = "deepseek.v3.2"


def enabled() -> bool:
    """The kill switch: ``INVESTIGATE_ENABLED=1`` (or true/yes)."""
    return os.environ.get("INVESTIGATE_ENABLED", "").strip().lower() in ("1", "true", "yes")


def planner_model(base: Any) -> str:
    """The model id ``planner_provider(base)`` uses, without building a provider (for
    ``/api/health``)."""
    if getattr(base, "name", "") != "bedrock-converse":
        return str(getattr(base, "model", "?"))
    return os.environ.get("PLANNER_MODEL") or DEFAULT_PLANNER_MODEL


def planner_provider(base: Any) -> Any:
    """The one provider for every investigation decision (planner, analyst, follow-up,
    writer): ``PLANNER_MODEL`` (default DeepSeek V3.2) on Bedrock Converse when the product
    runs on Bedrock Converse; otherwise the product's own provider (offline: the fake)."""
    if getattr(base, "name", "") != "bedrock-converse":
        return base
    from agentic_reporting.core.providers.router import get_provider
    return get_provider("bedrock-converse", planner_model(base))


HEALTH_CAPS = ("tasks_per_round", "rounds", "model_calls", "usd", "hard_stop_seconds")


def health_caps() -> dict[str, Any] | None:
    """The caps a run is held to, as the run reads them (``limits.caps()``: the playbook's caps
    with the environment overrides applied), for the page's limit meters. None when the
    playbook cannot be read (health must still answer)."""
    from agentic_reporting.agents.investigation.limits import caps
    try:
        c = caps()
    except Exception:  # noqa: BLE001  health answers; the page then shows plain counts
        return None
    return {k: getattr(c, k) for k in HEALTH_CAPS}


def health(app: Any) -> dict[str, Any]:
    """What ``/api/health`` says about investigations: the kill switch, the planner model
    the investigator really uses (the one already built for this process, if any), and the
    caps a run is held to (``health_caps``)."""
    built = getattr(app, "_investigate_planner", None)
    model = (str(getattr(built, "model", "?")) if built is not None
             else planner_model(getattr(app, "sql_p", None)))
    return {"enabled": enabled(), "planner_model": model, "caps": health_caps()}


@dataclass
class Investigator:
    db: Path
    planner: Any
    docs: Any = None                  # chat.Documents
    forecasts: Any = None             # forecast_chat.Forecasts or a store path
    graph: Any = None                 # graph_chat.Graph
    store: Any = None                 # state store for the run record
    owner: str = "org"
    admit: Callable[[], str | None] | None = None      # None: go ahead; else the limit text
    charge_calls: Callable[[int], None] | None = None  # model calls past the first one
    playbook_path: str | None = None
    planner_mode: str = ""            # "": the environment's or the playbook's (code_first.mode_of)
    run_caps: Any = None              # playbook.Caps of this run; None: the playbook's (limits.caps)

    def __call__(self, question: str, g: Any, idx: Any, lr: Any, *,
                 metric: str | None = None) -> Any:
        gate = decide(question, self.db, Reading(g, idx, lr), metric=metric)
        if gate.kind == "no":
            return None
        if gate.kind == "ask":
            record.log("-", "gate", kind="ask", reason=gate.reason, question=question[:300])
            return gate.answer
        if self.admit is not None and (why := self.admit()):
            from agentic_reporting.agents.sales_chat.chat import ChatAnswer
            record.log("-", "gate", kind="limited", question=question[:300])
            return ChatAnswer("limited", question, why)
        return investigate(self, gate, question)


def _metered(inv: Investigator, meter: Any) -> tuple[Any, Any, Any]:
    from agentic_reporting.agents.investigation.limits import Metered
    planner = Metered(inv.planner, meter)
    docs = (replace(inv.docs, provider=Metered(inv.docs.provider, meter))
            if inv.docs is not None else None)
    graph = None
    if inv.graph is not None:
        graph = replace(inv.graph, provider=Metered(inv.graph.provider, meter),
                        fallback=Metered(inv.graph.fallback, meter)
                        if inv.graph.fallback is not None else None)
    return planner, docs, graph


def prepare(inv: Investigator, gate: Gate, question: str) -> tuple[Any, dict[str, Any], str]:
    """Build the run on this thread: the playbook, the meter, the metered providers, warm
    caches, completeness, the totals, the data gaps. Returns ``(run or None, the answer's
    common fields, why there is no run)``."""
    from agentic_reporting.agents.investigation import code_first, completeness, cuts, playbook
    from agentic_reporting.agents.investigation.graph import gaps
    from agentic_reporting.agents.investigation.limits import Meter, caps
    from agentic_reporting.agents.investigation.lines import gap_notes, nice
    from agentic_reporting.agents.investigation.periods import anchor_of
    from agentic_reporting.agents.investigation.run import Board, Run
    from agentic_reporting.agents.investigation.warm import warm
    from agentic_reporting.agents.sales_chat.chat import knowledge
    s, pp = gate.scope, gate.periods
    assert s is not None and pp is not None
    pb = playbook.load(inv.playbook_path)
    meter = Meter(inv.run_caps or caps(pb))
    inv_id = record.new_id()
    board = Board(inv_id, question)
    planner, docs, graph = _metered(inv, meter)
    warm(inv.db, provider=inv.planner)
    g, _ = knowledge(inv.db)
    mdef = g.nodes[f"metric:{s.metric}"]
    # One honest stage for the measurement before the plan. Its queries are compiled by code,
    # so the chat route's inner "write_sql" / "run_sql" stages are not reported here.
    with progress.stage("measure"), progress.reporting(None):
        comp = completeness.check(s, pp.a, pp.b, inv.db)
        total = cuts.run_cut(s, None, pp, inv.db)
        anchor = anchor_of(inv.db, s.metric)
        base = dict(metric={"name": s.metric, **{k: mdef.get(k) for k in (
                        "label", "expression", "grain", "time_column", "description", "owner",
                        "unit")}},
                    filters=[f.model_dump(include={"column", "label", "values", "phrases",
                                                   "alternatives"}) for f in s.filters],
                    time_range={"start": pp.b.start, "end": pp.b.end, "phrase": nice(pp.b),
                                "rule": pp.understood, "column": mdef.get("time_column")},
                    data_as_of=anchor.isoformat() if anchor else None,
                    assumptions=[*gate.understood, *comp.notes])
        if total.status != "ok":
            return None, base, (f"There is no {s.metric_label} to compare in {nice(pp.a)} and "
                                f"{nice(pp.b)}: {total.note or total.status}.")
        run = Run(id=inv_id, question=question, db=Path(inv.db), scope=s, periods=pp,
                  completeness=comp, total=total, pb=pb, meter=meter, planner=planner,
                  board=board, docs=docs, forecasts=inv.forecasts, graph=graph,
                  gaps=gaps(s, pp, inv.db), named_cuts=gate.named_cuts,
                  understood=gate.understood, anchor=anchor.isoformat() if anchor else None,
                  owner=inv.owner, planner_mode=code_first.mode_of(pb, inv.planner_mode))
        if run.material_gaps():
            run.like = cuts.like_for_like(s, None, pp, inv.db, comp)
    board.understood = list(gate.understood)
    # what the page shows: one plain line per real gap, written by code from the gaps
    board.data_notes = (gap_notes(run.gaps, pp, pb.rules.data_gap.material_share)
                        or list(comp.notes))
    return run, base, ""


def investigate(inv: Investigator, gate: Gate, question: str) -> Any:
    """Prepare the run, run the graph, and turn its result into a ``ChatAnswer``."""
    from agentic_reporting.agents.investigation.graph import execute
    from agentic_reporting.agents.sales_chat.chat import ChatAnswer
    run, base, why = prepare(inv, gate, question)
    if run is None:
        return ChatAnswer("refused", question, why, **base)
    from agentic_reporting.core import tracing
    tracing.annotate(investigation=run.id)       # the trace names its run record ...
    record.log(run.id, "started", question=question[:300], metric=run.scope.metric,
               periods=[run.periods.a.label, run.periods.b.label], owner=inv.owner,
               trace_id=tracing.trace_id())     # ... and the run's first log line names its trace
    try:
        state = execute(run, inv.store)
    except Exception as e:  # noqa: BLE001  a fault in the run must not take the chat down
        record.log(run.id, "failed", error=f"{type(e).__name__}: {str(e)[:300]}")
        return ChatAnswer("refused", question, "The investigation could not finish. Ask for "
                          "the numbers of the two periods instead.", **base)
    written = state["written"]
    wire = run.board.final or run.board.wire(run.meter)
    m = run.meter.to_dict()
    if inv.charge_calls is not None and m["model_calls"] > 1:
        try:
            inv.charge_calls(m["model_calls"] - 1)
        except Exception as e:  # noqa: BLE001  the answer is already paid for
            record.log(run.id, "charge_failed", error=type(e).__name__)
    record.log(run.id, "finished", status=wire.status, answer_mode=written.answer_mode,
               model_calls=m["model_calls"], cost_usd=m["cost_usd"], ms=m["ms"])
    return ChatAnswer("answered", question, written.text, route="investigate",  # type: ignore[arg-type]
                      answer_mode=written.answer_mode, check=written.check,  # type: ignore[arg-type]
                      investigation=wire.model_dump(),
                      model=f"{run.planner.name}/{run.planner.model}",
                      input_tokens=m["input_tokens"], output_tokens=m["output_tokens"],
                      cost_usd=m["cost_usd"], **base)


def readable_by(investigator: Investigator, groups: frozenset[str]) -> Investigator:
    """The investigator with only the documents these groups may read."""
    docs = investigator.docs
    if docs is None:
        return investigator
    return replace(investigator, docs=replace(docs, chunks=docs.readable(groups)))


def investigator_for(app: Any, *, owner: str = "org", store: Any = None,
                     admit: Callable[[], str | None] | None = None,
                     charge_calls: Callable[[int], None] | None = None) -> Investigator:
    """An investigator over a chat app's database, documents, forecasts and graph."""
    planner = getattr(app, "_investigate_planner", None)
    if planner is None:
        planner = planner_provider(app.sql_p)
        app._investigate_planner = planner          # one per process (its client is reused)
    return Investigator(Path(app.db), planner, docs=app.docs,
                        forecasts=app.current_forecasts(), graph=app.knowledge_graph(),
                        store=store, owner=owner, admit=admit, charge_calls=charge_calls)
