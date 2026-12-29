"""Arm B of the investigation eval: ONE agent with all the tools, one context, in series.

    agent = SingleAgent(db, planner, docs=docs, forecasts=forecasts)
    answer = chat.ask(question, db, sql_p, ans_p,
                      options=AskOptions(investigator=agent, ...))   # same hook as the product

The question "would one agent with tools not do the same?" needs a single agent that is given
every fair advantage, so it gets exactly what the product's specialists get, minus the planner,
the parallel fan-out, the checker's repair and the code-written lines:

* **The same gate and scope** (``investigation.gate.decide`` and ``investigator.prepare``): the
  metric, filters and periods resolved by code, the totals, the data gaps and like-for-like
  total computed before any model call, the same clarify / refuse answers. The tools are bound
  to that scope: the model never writes a metric, a filter or a date (as in the product).
* **The same model** (``PLANNER_MODEL``, default DeepSeek V3.2, temperature 0) through Bedrock
  Converse's native tool use (``toolChoice: any``; one tool call or several per turn).
* **Four tools** over the product's own machinery: ``run_cut`` (``investigation.cuts.run_cut``:
  SQL compiled by code, sum-checked, so its SQL is as safe as the product's), ``forecast_check``
  (``forecast_evidence.expected``), ``search_documents`` (the documents specialist:
  code-eligible promotions and data notes, ``DocIndex.retrieve``, cited by the documents model),
  ``ask_graph`` (the relationships specialist; skipped with a note when no graph is set up),
  plus ``final_answer``. Up to 12 tool calls (``MAX_TOOLS``), then it must answer.
* **The same playbook text**: the agent catalogue (what each tool finds, when to use it, when
  not), the planner's rules, the analyst's cut and drill-down prompts and the writer's rules
  with the forbidden cause words, all read from ``skills/investigate-a-change/``.
* **The same caps**: one ``limits.Meter`` with the playbook's caps (16 model calls including the
  documents model's, $0.02, 60 s to start writing, 75 s hard stop). Before a call that could
  pass a cap (calls, 75% of the dollars, the writer's start time) the agent is made to answer.
* **Its final text is NOT repaired**: no code-written lead, no number check with a retry. The
  product's checker (``investigation.checker.check_text``: numbers against the tool results'
  facts, the cause words) is run on it and its verdict recorded, nothing more.

Offline (``ScriptedClient``) a fixed policy stands in for the model: two cuts, the forecast,
the documents, then an answer built from the results. It proves the loop and the labels, not a
model.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_TOOLS = 12
ANSWER_SENTENCES = 5           # the product: up to 2 code-written lead lines + a 3-sentence summary
STEP_TOKENS = 1200
COST_SHARE = 0.75              # answer now once 75% of the dollar cap is spent


# --- the model client ------------------------------------------------------------------------------

@dataclass
class Step:
    content: list[dict[str, Any]]          # Converse content blocks (text / toolUse)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    ms: int = 0


class ConverseClient:
    """One Converse call per turn with native tools, on the planner provider's client."""

    def __init__(self, provider: Any) -> None:
        self.provider = provider
        self.name, self.model = provider.name, provider.model

    def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
             force: str | None = None) -> Step:
        from agentic_reporting.core.providers import pricing
        pricing.require_price(self.model)
        choice = {"tool": {"name": force}} if force else {"any": {}}
        t0 = time.perf_counter()
        resp = self.provider.client.converse(
            modelId=self.model, system=[{"text": system}], messages=messages,
            inferenceConfig={"maxTokens": STEP_TOKENS, "temperature": 0.0},
            toolConfig={"tools": [{"toolSpec": t} for t in tools], "toolChoice": choice})
        u = resp.get("usage", {})
        tin, tout = int(u.get("inputTokens", 0)), int(u.get("outputTokens", 0))
        return Step(resp["output"]["message"]["content"], tin, tout,
                    pricing.estimate_cost(self.model, tin, tout),
                    int((time.perf_counter() - t0) * 1000))


class ScriptedClient:
    """Offline stand-in: a fixed policy over the tools (two cuts, the forecast, the documents
    on the top mover), then an answer written from the results. Not a model."""

    name, model = "scripted", "single-agent-policy"

    def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
             force: str | None = None) -> Step:
        results = [json.loads(b["toolResult"]["content"][0]["text"]) for m in messages
                   if m["role"] == "user" for b in m["content"] if "toolResult" in b]
        cuts = next(t for t in tools if t["name"] == "run_cut")
        allowed = cuts["inputSchema"]["json"]["properties"]["cut"]["enum"]
        order = [c for c in ("channel", "product_category", "sales_territory_group",
                             "product_subcategory") if c in allowed] or allowed
        done = [r for r in results if r.get("tool") == "run_cut"]
        n = len(results)
        if force is None and len(done) < 2 and len(done) < len(order):
            return self._use("run_cut", {"cut": order[len(done)]}, n)
        if force is None and not any(r.get("tool") == "forecast_check" for r in results):
            return self._use("forecast_check", {}, n)
        top = _top_mover(done)
        if force is None and not any(r.get("tool") == "search_documents" for r in results):
            return self._use("search_documents", {"names": [top] if top else []}, n)
        return self._use("final_answer", {"text": _scripted_text(system, done)}, n)

    @staticmethod
    def _use(name: str, args: dict[str, Any], n: int) -> Step:
        return Step([{"toolUse": {"toolUseId": f"s{n}", "name": name, "input": args}}],
                    input_tokens=100, output_tokens=20)


def _top_mover(cut_results: list[dict[str, Any]]) -> str | None:
    best = None
    for r in cut_results:
        for m in r.get("parts", []):
            s = m.get("share_of_change_pct")
            if s is not None and s > 0 and (best is None or s > best[0]):
                best = (s, m["part"])
    return best[1] if best else None


def _scripted_text(system: str, cut_results: list[dict[str, Any]]) -> str:
    out = []
    notes = system.split("DATA NOTES (from code", 1)[1].split("\n\n", 1)[0] if \
        "DATA NOTES (from code" in system else ""
    if "- none" not in notes and notes.strip():
        out.append("The data is incomplete for these periods, so they are not like for like.")
    if cut_results:
        r = cut_results[0]
        out.append(f"The total changed from {r['total_a']:,.2f} to {r['total_b']:,.2f}.")
        tops = [m for m in r["parts"] if (m.get("share_of_change_pct") or 0) > 0][:1]
        out += [f"{m['part']} accounts for {m['share_of_change_pct']:.1f}% of the change."
                for m in tops]
    return " ".join(out) or "No result."


@dataclass
class Conversation:
    """The single agent's run so far: what it was given, the messages, the trace, the findings
    of its tools, and how it ended."""

    system: str
    tools: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    trace: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    text: str | None = None
    stop: str = ""
    n_tools: int = 0


def answer_now_reason(n_tools: int, max_tools: int, meter: Any, caps: Any) -> str:
    """Why the agent must answer this turn (a cap it would otherwise pass), or ""."""
    if n_tools >= max_tools:
        return f"{max_tools} tool calls used"
    if meter.calls >= caps.model_calls - 1:
        return "one model call left"
    if meter.cost_usd >= COST_SHARE * caps.usd:
        return f"{COST_SHARE:.0%} of the ${caps.usd} cap spent"
    if meter.elapsed() >= caps.writer_start_seconds:
        return f"the writer starts by {caps.writer_start_seconds:.0f} s"
    return ""


# --- the agent -------------------------------------------------------------------------------------

@dataclass
class SingleAgent:
    db: Path
    planner: Any                         # the provider the product uses for its decisions
    docs: Any = None
    forecasts: Any = None
    graph: Any = None
    client: Any = None                   # ConverseClient(planner) or ScriptedClient()
    max_tools: int = MAX_TOOLS
    playbook_path: str | None = None
    last: dict[str, Any] = field(default_factory=dict)     # the last run's trace (for the eval)

    def __call__(self, question: str, g: Any, idx: Any, lr: Any, *,
                 metric: str | None = None) -> Any:
        from agentic_reporting.agents.investigation.gate import Reading, decide
        gate = decide(question, self.db, Reading(g, idx, lr), metric=metric)
        if gate.kind == "no":
            return None
        if gate.kind == "ask":
            return gate.answer
        return self.investigate(gate, question)

    # -- the loop ---------------------------------------------------------------------------------
    def investigate(self, gate: Any, question: str) -> Any:
        from agentic_reporting.agents.investigation.investigator import Investigator, prepare
        from agentic_reporting.agents.sales_chat.chat import ChatAnswer
        inv = Investigator(Path(self.db), self.planner, docs=self.docs, forecasts=self.forecasts,
                           graph=self.graph, playbook_path=self.playbook_path)
        run, base, why = prepare(inv, gate, question)
        if run is None:
            return ChatAnswer("refused", question, why, **base)
        client = self.client or ConverseClient(self.planner)
        conv = Conversation(system_prompt(run, self.max_tools), tool_specs(run), [
            {"role": "user", "content": [{"text": (
                f"QUESTION: {question}\nInvestigate with the tools, then call final_answer.")}]}])
        while self.take_turn(run, client, conv):
            pass                    # one model turn per pass, until it answers or stops
        return self.answer(run, client, conv, question, base)

    def take_turn(self, run: Any, client: Any, conv: Conversation) -> bool:
        """One model turn and the tools it called; False once the run has ended (answered,
        a cap reached or the model call failed)."""
        from agentic_reporting.agents.investigation.limits import CallUsage, CapReached
        meter = run.meter
        why_force = answer_now_reason(conv.n_tools, self.max_tools, meter, run.caps)
        force = "final_answer" if why_force else None
        try:
            meter.check()
        except CapReached as e:
            conv.stop = f"cap: {e}"
            return False
        try:
            st = client.step(conv.system, conv.messages, conv.tools, force)
        except Exception as e:  # noqa: BLE001  a failed model call ends the run, unanswered
            conv.stop = f"model call failed: {type(e).__name__}: {str(e)[:200]}"
            return False
        meter.charge("single-agent", f"{client.name}/{client.model}",
                     CallUsage(1, st.input_tokens, st.output_tokens, st.cost_usd, st.ms))
        conv.messages.append({"role": "assistant", "content": st.content})
        uses = [b["toolUse"] for b in st.content if "toolUse" in b]
        conv.trace.append({"turn": len(conv.trace) + 1, "forced": why_force or None,
                           "calls": [{"name": u["name"], "input": u.get("input")} for u in uses],
                           "text": "".join(b.get("text", "") for b in st.content)[:500],
                           "input_tokens": st.input_tokens, "output_tokens": st.output_tokens,
                           "ms": st.ms})
        final = next((u for u in uses if u["name"] == "final_answer"), None)
        if final is not None or not uses:
            conv.text = (str((final or {}).get("input", {}).get("text", "")) if final else
                         "".join(b.get("text", "") for b in st.content))
            conv.stop = "final_answer" if final else "answered in plain text"
            return False
        results = []
        for u in uses:
            conv.n_tools += 1
            out = self.execute(run, u["name"], u.get("input") or {}, conv.n_tools, conv.findings)
            results.append({"toolResult": {"toolUseId": u["toolUseId"],
                                           "content": [{"text": json.dumps(out)}]}})
        conv.messages.append({"role": "user", "content": results})
        return True

    def answer(self, run: Any, client: Any, conv: Conversation, question: str,
               base: dict[str, Any]) -> Any:
        """The chat answer: the agent's own text as it wrote it (checked, never repaired), or a
        refusal when it wrote none."""
        from agentic_reporting.agents.sales_chat.chat import ChatAnswer
        text = " ".join((conv.text or "").split())
        m = run.meter.to_dict()
        self.last = {"trace": conv.trace, "stop": conv.stop, "tool_calls": conv.n_tools,
                     "system": conv.system, "tools": [t["name"] for t in conv.tools]}
        inv_dump = {"arm": "B", "plan_source": "single agent", "findings": conv.findings,
                    "tool_calls": conv.n_tools, "stop": conv.stop, "trace": conv.trace,
                    "model_calls": m["model_calls"], "cost_usd": m["cost_usd"], "ms": m["ms"],
                    "data_notes": list(run.completeness.notes)}
        if not text:
            return ChatAnswer("refused", question, "", route="investigate",  # type: ignore[arg-type]
                              investigation=inv_dump, model=f"{client.name}/{client.model}",
                              input_tokens=m["input_tokens"], output_tokens=m["output_tokens"],
                              cost_usd=m["cost_usd"], **base)
        verdict = checker_verdict(run, text, conv.findings)
        inv_dump["check"] = verdict
        return ChatAnswer("answered", question, text, route="investigate",  # type: ignore[arg-type]
                          answer_mode="model", check=verdict, investigation=inv_dump,
                          model=f"{client.name}/{client.model}", input_tokens=m["input_tokens"],
                          output_tokens=m["output_tokens"], cost_usd=m["cost_usd"], **base)

    # -- the tools --------------------------------------------------------------------------------
    def execute(self, run: Any, name: str, args: dict[str, Any], n: int,
                findings: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            if name == "run_cut":
                return tool_run_cut(run, args, findings)
            if name == "forecast_check":
                return tool_forecast(run, findings)
            if name == "search_documents":
                return tool_documents(run, args, n, findings)
            if name == "ask_graph":
                return tool_graph(run, args, n, findings)
            return {"tool": name, "error": f"unknown tool {name!r}"}
        except Exception as e:  # noqa: BLE001  a tool error is a result the model reads
            return {"tool": name, "error": f"{type(e).__name__}: {str(e)[:200]}"}


# --- tools -------------------------------------------------------------------------------------------

def _r(v: Any, n: int = 2) -> Any:
    return round(float(v), n) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def cut_parts(c: Any, run: Any, within: Any) -> list[dict[str, Any]]:
    """Each part of a cut (and the rest) with its values; for an additive metric its share of
    the change, and inside a drill-down its share of the whole change."""
    whole = run.total.change
    parts = []
    for m in [*c.members, *([c.others] if c.others else [])]:
        p = {"part": m.label, "a": _r(m.a), "b": _r(m.b), "change": _r(m.change)}
        if run.scope.additive:
            p["share_of_change_pct"] = _r(100 * m.share, 1) if m.share is not None else None
            if within is not None:
                p["share_of_whole_change_pct"] = (_r(100 * m.change / whole, 1)
                                                  if m.change is not None and whole else None)
        parts.append(p)
    return parts


def drill_offers(c: Any, cut: str, run: Any) -> list[dict[str, Any]]:
    """What the product's analyst is offered for a drill-down: the top two parts that moved
    with the total, and the cuts allowed inside each."""
    from agentic_reporting.agents.investigation import cuts as cutmod
    from agentic_reporting.agents.investigation.dims import allowed
    from agentic_reporting.agents.investigation.plan import Within
    inside = []
    for m in sorted((m for m in c.members if (m.share or 0) > 0
                     and m.label != cutmod.NO_LABEL), key=lambda m: -(m.share or 0))[:2]:
        try:
            w = Within(dimension=cut, member=m.label)
            f = cutmod._within_filter(w, run.scope, run.db, cutmod.DEFAULT_METRICS)
            opts = allowed(run.scope.model_copy(update={"filters": [*run.scope.filters, f]}),
                           run.db)
        except Exception:  # noqa: BLE001  a part that cannot be a filter offers no drill
            continue
        if opts:
            inside.append({"inside_cut": cut, "inside_part": m.label, "cuts": opts})
    return inside


def cut_finding(cut: str, within: Any, run: Any, parts: list[dict[str, Any]]) -> dict[str, Any]:
    """A cut's result as a sales finding, in the product's table shape."""
    from agentic_reporting.agents.investigation.dims import by_name
    from agentic_reporting.agents.investigation.lines import nice
    return {"cut": cut, "inside": within.model_dump() if within else None,
            "agent": "sales", "title": f"by {by_name(cut).label}"
            + (f", inside {within.member}" if within else ""),
            "status": "ok", "lines": [],
            "table": {"columns": [by_name(cut).label, nice(run.periods.a),
                                  nice(run.periods.b), "change",
                                  "share of change (%)"],
                      "rows": [[p["part"], p["a"], p["b"], p["change"],
                                p.get("share_of_change_pct")] for p in parts]},
            "sources": []}


def tool_run_cut(run: Any, args: dict[str, Any], findings: list[dict[str, Any]]) -> dict[str, Any]:
    from agentic_reporting.agents.investigation import cuts as cutmod
    from agentic_reporting.agents.investigation.dims import allowed, by_name
    from agentic_reporting.agents.investigation.plan import Within
    cut = str(args.get("cut", ""))
    within = None
    if args.get("inside_cut") or args.get("inside_part"):
        if not (args.get("inside_cut") and args.get("inside_part")):
            return {"tool": "run_cut", "error": "give both inside_cut and inside_part, or neither"}
        within = Within(dimension=str(args["inside_cut"]), member=str(args["inside_part"]))
    if cut not in allowed(run.scope, run.db):
        return {"tool": "run_cut", "error": f"{cut!r} is not a cut this scope allows"}
    key = (cut, within.dimension if within else None, within.member if within else None)
    seen = {(f["cut"], (f.get("inside") or {}).get("dimension"),
             (f.get("inside") or {}).get("member")) for f in findings if f.get("cut")}
    if key in seen:
        return {"tool": "run_cut", "error": "this exact cut has already run: its result is "
                "above. To look inside one part, pass inside_cut and inside_part (see "
                "split_inside in that result); or pick another cut."}
    c = cutmod.run_cut(run.scope, cut, run.periods, run.db, cutmod.CutOptions(within=within))
    parts = cut_parts(c, run, within)
    out = {"tool": "run_cut", "cut": cut, "label": by_name(cut).label,
           "inside": within.model_dump() if within else None, "status": c.status,
           "note": c.note, "total_a": _r(c.total_a), "total_b": _r(c.total_b),
           "change": _r(c.change), "change_pct": _r(c.change_pct, 1), "parts": parts}
    if c.status == "ok" and within is None:
        out["split_inside"] = drill_offers(c, cut, run)
    if c.status == "ok" and c.members:
        findings.append(cut_finding(cut, within, run, parts))
    return out


def tool_forecast(run: Any, findings: list[dict[str, Any]]) -> dict[str, Any]:
    from agentic_reporting.agents.investigation.forecast_evidence import EvidenceOptions, expected
    from agentic_reporting.agents.investigation.planner import availability
    av = availability(run, 1)["forecast"]
    if av != "available":
        return {"tool": "forecast_check", "status": "not available", "why": av}
    ev = expected(run.scope, run.periods, run.db, run.forecasts,
                  EvidenceOptions(run.completeness))
    rows = [{"period": r.period, "p10": r.p10, "p50": r.p50, "p90": r.p90, "actual": r.actual}
            for r in ev.rows]
    findings.append({"agent": "forecast", "title": "Forecast against actual", "status": ev.status,
                     "lines": [], "sources": [],
                     "table": {"columns": ["period", "p10", "p50", "p90", "actual"],
                               "rows": [[r["period"], r["p10"], r["p50"], r["p90"], r["actual"]]
                                        for r in rows]} if rows else None})
    return {"tool": "forecast_check", "status": ev.status, "series": ev.series, "rows": rows,
            "note": ev.note}


def tool_documents(run: Any, args: dict[str, Any], n: int,
                   findings: list[dict[str, Any]]) -> dict[str, Any]:
    from agentic_reporting.agents.investigation.agents import documents
    from agentic_reporting.agents.investigation.tasks import Task
    if run.docs is None:
        return {"tool": "search_documents", "status": "not available",
                "why": "no documents are set up here"}
    names = [str(x) for x in (args.get("names") or []) if str(x).strip()][:4]
    t = Task(id=f"b{n}", agent="documents", ask="Which promotions or data notes were recorded?",
             terms=names)
    res = documents(run, t)
    w = res.found[0].wire if res.found else None
    if w is None:
        return {"tool": "search_documents", "status": res.status, "note": res.note}
    findings.append({"agent": "documents", "title": w.title, "status": w.status,
                     "lines": list(w.lines), "table": None,
                     "sources": [{"id": s.id, "title": s.title} for s in w.sources]})
    return {"tool": "search_documents", "status": w.status, "found": list(w.lines),
            "sources": [s.title for s in w.sources], "note": w.note}


def tool_graph(run: Any, args: dict[str, Any], n: int,
               findings: list[dict[str, Any]]) -> dict[str, Any]:
    from agentic_reporting.agents.investigation.agents import relationships
    from agentic_reporting.agents.investigation.tasks import Task
    if run.graph is None:
        return {"tool": "ask_graph", "status": "not available",
                "why": "no knowledge graph is set up here"}
    t = Task(id=f"b{n}", agent="relationships", ask="What belongs to it?",
             mover=str(args.get("name", "")), mover_cut=str(args.get("kind", "")))
    res = relationships(run, t)
    w = res.found[0].wire if res.found else None
    if w is None:
        return {"tool": "ask_graph", "status": res.status, "note": res.note}
    findings.append({"agent": "relationships", "title": w.title, "status": w.status,
                     "lines": list(w.lines), "table": None, "sources": []})
    return {"tool": "ask_graph", "status": w.status, "found": list(w.lines), "note": w.note}


def tool_specs(run: Any) -> list[dict[str, Any]]:
    """The tools as Converse ``toolSpec``s; descriptions from the playbook's catalogue."""
    from agentic_reporting.agents.investigation.dims import allowed, by_name, catalogue
    from agentic_reporting.agents.investigation.planner import RELATIONS, availability
    av = availability(run, 1)
    about = {a.name: (f"{a.label}: finds {a.finds.strip()} Use when: {a.use_when.strip()} "
                      f"Not when: {a.not_when.strip()}") for a in run.pb.agents.agents}
    cuts = allowed(run.scope, run.db)
    every = [d.name for d in catalogue()]
    cut_help = "; ".join(f"{c} = {by_name(c).label}" for c in cuts)

    def status(agent: str) -> str:
        return "" if av.get(agent) == "available" else f" [{av.get(agent)}]"

    obj = {"type": "object"}
    return [
        {"name": "run_cut", "description": (
            about["sales"] + " This tool runs ONE cut: the metric in both periods split by one "
            f"cut ({cut_help}); optionally inside one part of another cut (a drill-down: "
            "inside_cut and inside_part, the part's name copied from an earlier result)."
            + status("sales")),
         "inputSchema": {"json": {**obj, "properties": {
             "cut": {"type": "string", "enum": cuts, "description": "the cut to split by"},
             "inside_cut": {"type": "string", "enum": every,
                            "description": "drill-down: the cut of the part to look inside"},
             "inside_part": {"type": "string",
                             "description": "drill-down: the part's name, copied exactly"}},
             "required": ["cut"]}}},
        {"name": "forecast_check", "description": about["forecast"] + status("forecast"),
         "inputSchema": {"json": {**obj, "properties": {}}}},
        {"name": "search_documents", "description": (
            about["documents"] + " Optionally narrowed to promotions whose title names one of "
            "the given parts (for example the top movers)." + status("documents")),
         "inputSchema": {"json": {**obj, "properties": {
             "names": {"type": "array", "items": {"type": "string"},
                       "description": "names of parts to search for (optional)"}}}}},
        {"name": "ask_graph", "description": about["relationships"] + status("relationships"),
         "inputSchema": {"json": {**obj, "properties": {
             "name": {"type": "string", "description": "the name to expand, copied exactly"},
             "kind": {"type": "string", "enum": sorted(RELATIONS),
                      "description": "the cut the name belongs to"}},
             "required": ["name", "kind"]}}},
        {"name": "final_answer", "description": (
            "Give the final answer to the person who asked. Call it once, last."),
         "inputSchema": {"json": {**obj, "properties": {
             "text": {"type": "string", "description": (
                 f"the answer: at most {ANSWER_SENTENCES} plain sentences")}},
             "required": ["text"]}}},
    ]


def _rules(text: str, start: str) -> str:
    return text.split(start, 1)[1].strip() if start in text else text


def system_prompt(run: Any, max_tools: int = MAX_TOOLS) -> str:
    """What the single agent is told: the scope and data notes code resolved, the playbook."""
    from agentic_reporting.agents.investigation.planner import availability, scope_lines
    pb, caps = run.pb, run.caps
    av = availability(run, 1)
    notes = list(run.completeness.notes)
    words = ", ".join(f'"{w}"' for w in pb.rules.cause_words)
    return "\n".join([
        "You investigate why one sales number changed between two periods, for the "
        "AdventureWorks sales assistant. You work alone: you decide which tools to call, "
        f"read their results, call more, at most {max_tools} tool calls in all, then call "
        "final_answer with the answer for the person who asked.",
        "",
        "SCOPE (resolved by code; every tool already uses it, so you never pass a metric, a "
        "filter or a date):", *[f"- {x}" for x in scope_lines(run)],
        "",
        "DATA NOTES (from code: true for these two periods):",
        *([f"- {x}" for x in notes] or ["- none"]),
        "",
        "AVAILABLE:", *[f"- {a}: {v}" for a, v in av.items()],
        "",
        "THE TOOLS (what each can find; the same catalogue the product's planner reads):",
        pb.catalogue(),
        "",
        "HOW TO INVESTIGATE (the planner's rules; a task is a tool call for you):",
        _rules(pb.prompt("planner", catalogue=""), "Rules:"),
        "",
        "HOW TO SPLIT THE NUMBER (the sales analyst's prompts; a cut is one run_cut call):",
        pb.prompt("cuts", max_cuts=caps.cuts_per_task),
        pb.prompt("drills", max_drills=caps.drills_per_task),
        "Then, as the product's second round does: split the biggest mover further when that "
        "can show where inside it the change sits, and search the documents for the top "
        "movers' names.",
        "",
        "HOW TO WRITE THE ANSWER (the product's writer rules; your LINES are your tool results):",
        pb.prompt("writer", max_sentences=ANSWER_SENTENCES, cause_words=words),
        "Rule 3 does not apply to you: nothing is shown above your answer. When DATA NOTES say "
        "a source has no data for part of a period, say that FIRST, with the like-for-like "
        "change when a tool result shows it (the parts complete in both periods). Say whether "
        "the forecast expected it when you checked. Use the numbers exactly as the tool "
        "results give them (rounding is fine); never compute a new number. Write no currency "
        "sign ($): write 3,322,795 or 3.3 million, with the direction in words (fell, rose).",
    ])


# --- the checker's verdict on the final text (recorded, never used to repair) ----------------------

def checker_verdict(run: Any, text: str, findings: list[dict[str, Any]]) -> dict[str, Any]:
    """The product's final-text check (``checker.check_text``): every number against the facts
    of the agent's own tool results, and the cause words."""
    from agentic_reporting.agents.investigation.checker import KnownFacts, check_text, summary_of
    facts, names = facts_of(findings, run)
    years = sorted({int(y) for y in re.findall(r"\b(20\d\d)\b", text)}
                   | {int(d[:4]) for d in (run.periods.a.start, run.periods.b.end)})
    years = [y for y in years if 2010 <= y <= 2014] or years
    chk, problems = check_text(text, KnownFacts(facts, years, names), run)
    return summary_of(chk, problems)


def facts_of(findings: list[dict[str, Any]], run: Any) -> tuple[dict[str, float], list[str]]:
    from eval.investigate_eval import derived_facts
    facts, names = derived_facts(findings, run.total.change, run.scope.additive)
    facts.update({"total.a": run.total.total_a or 0.0, "total.b": run.total.total_b or 0.0,
                  "total.change": run.total.change or 0.0})
    if run.total.change_pct is not None:
        facts["total.pct"] = round(run.total.change_pct, 1)
    if run.like is not None and run.like.status == "ok":
        facts.update({"like.a": run.like.total_a or 0.0, "like.b": run.like.total_b or 0.0,
                      "like.change": run.like.change or 0.0})
        if run.like.change_pct is not None:
            facts["like.pct"] = round(run.like.change_pct, 1)
    for i, g in enumerate(run.gaps):
        facts[f"gap{i}.missing"], facts[f"gap{i}.days"] = g.missing_days, g.period_days
    names += [v for f in run.scope.filters for v in f.values]
    return facts, names
