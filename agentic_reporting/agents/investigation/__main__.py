"""Run one investigation by hand and print everything it did.

    python -m agentic_reporting.agents.investigation "Why did total sales fall in December 2013?"
    python -m agentic_reporting.agents.investigation "..." --provider bedrock-converse   # real models
    python -m agentic_reporting.agents.investigation "..." --json                         # the answer body

Offline (``--provider fake``) every model step fails over to its code rule (standard plan,
standard cuts, code lines): a way to see the fallbacks. With ``bedrock-converse`` the planner,
the analyst, the follow-up and the writer use ``PLANNER_MODEL`` (default DeepSeek V3.2); the
documents route uses the product's model (``LLM_MODEL``, default Gemma 3 12B). The forecast
store is ``--forecast-store`` (default ``$FORECAST_STORE``); the knowledge graph is used when
``NEPTUNE_GRAPH_ID`` is set. The run record goes to ``--state`` (default the local store).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from agentic_reporting.data.schema_graph import ROOT


def build(args: argparse.Namespace) -> tuple[Any, Any, Any]:
    from agentic_reporting.agents.investigation.investigator import Investigator, planner_provider
    from agentic_reporting.agents.sales_chat.chat.wiring import (
        default_forecast_store,
        documents_for,
        forecasts_for,
        get_providers,
    )
    db = Path(args.db)
    sql_p, ans_p = get_providers(args.provider, db)
    if args.provider == "fake":
        from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
        doc_p: Any = FakeRagProvider()
    else:
        doc_p = sql_p
    embedder = args.embedder or ("fake" if args.provider == "fake" else "titan")
    docs = documents_for(db, "retrieve", doc_p, embedder)
    store_path = args.forecast_store or default_forecast_store()
    forecasts = forecasts_for(store_path, args.provider, sql_p)
    graph = None
    if os.environ.get("NEPTUNE_GRAPH_ID"):          # built as cloud_api.CloudApp builds it
        from agentic_reporting.agents.sales_chat.graph_chat import Graph
        from agentic_reporting.core.providers.router import get_provider
        from agentic_reporting.data.graphdb import NeptuneBackend
        fb = os.environ.get("GRAPH_FALLBACK_MODEL")
        graph = Graph(NeptuneBackend(os.environ["NEPTUNE_GRAPH_ID"]), sql_p,
                      fallback=get_provider("bedrock-converse", fb) if fb else None)
    store = None
    if args.state != "off":
        from agentic_reporting.core.store import open_store
        store = open_store(args.state or None)
    inv = Investigator(db, planner_provider(sql_p), docs=docs, forecasts=forecasts,
                       graph=graph, store=store)
    return inv, sql_p, ans_p


def show(a: Any) -> str:
    """Everything one answer says and did, as plain lines for a terminal."""
    inv = a.investigation or {}
    out = [f"[{a.status}] route={a.route} answer_mode={a.answer_mode}", "", a.text, ""]
    for o in a.options:
        out.append(f"   option: {o.get('label')}  (ask: {o.get('rephrase') or o.get('metric')})")
    if not inv:
        return "\n".join(out)
    out.append(f"investigation {inv['id']}: {inv['status']} · plan {inv['plan_source']} · "
               f"{inv['model_calls']} model calls · ${inv['cost_usd']:.5f} · {inv['ms']} ms")
    out += [f"   understood: {u}" for u in inv["understood"]]
    out += [f"   data note: {n}" for n in inv["data_notes"]]
    out += _task_lines(inv["tasks"])
    out += _finding_lines(inv["findings"])
    if inv["unfinished"]:
        out.append("unfinished: " + "; ".join(inv["unfinished"]))
    chk = a.check or {}
    out.append(f"answer check: ok={chk.get('ok')} numbers={chk.get('numbers_checked')} "
               f"problems={chk.get('problems')}")
    out.append(f"tokens {a.input_tokens} in / {a.output_tokens} out · ${a.cost_usd:.5f} · "
               f"{a.latency_ms} ms · model {a.model}")
    return "\n".join(out)


def _task_lines(tasks: list[dict[str, Any]]) -> list[str]:
    """Each task of the run: round, agent, status, time and ask; then its steps and note."""
    out = ["tasks:"]
    for t in tasks:
        out.append(f"   {t['id']} r{t['round']} {t['label']:<15} {t['status']:<8} "
                   f"{t['ms'] if t['ms'] is not None else '-':>6} ms  {t['ask']}")
        out += [f"        step: {s}" for s in t["steps"]]
        if t["note"]:
            out.append(f"        note: {t['note']}")
    return out


def _finding_lines(findings: list[dict[str, Any]]) -> list[str]:
    """Each finding: its title and status, its lines, its sources and its note."""
    out = ["findings:"]
    for f in findings:
        out.append(f"   [{f['task_id']}] {f['title']} ({f['status']}, checked={f['checked']})")
        out += [f"        {line}" for line in f["lines"]]
        out += [f"        source: [{s['id']}] {s['title']}" for s in f["sources"]]
        if f["note"]:
            out.append(f"        note: {f['note'][:240]}")
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="python -m agentic_reporting.agents.investigation",
                                 description="Run one 'why did it change' investigation.")
    ap.add_argument("question")
    ap.add_argument("--db", default=str(ROOT / "samples" / "adventureworks.sqlite"))
    ap.add_argument("--provider", default="fake", help="fake | bedrock-converse")
    ap.add_argument("--metric", help="the governed metric (the answer to a clarifying question)")
    ap.add_argument("--embedder", default=None, help="default: fake offline, titan on Bedrock")
    ap.add_argument("--forecast-store", default=None, help="default: $FORECAST_STORE")
    ap.add_argument("--state", default="", help="state store URL for the run record "
                                                "(default $STATE_STORE or local; 'off')")
    ap.add_argument("--json", action="store_true", help="print the answer body as JSON")
    args = ap.parse_args(argv)
    from agentic_reporting.agents.sales_chat.chat import AskOptions, ask
    inv, sql_p, ans_p = build(args)
    t0 = time.perf_counter()
    options = AskOptions(metric=args.metric, documents=inv.docs, forecasts=inv.forecasts,
                         graph=inv.graph, investigator=inv, audit=None)
    a = ask(args.question, args.db, sql_p, ans_p, options=options)
    a.latency_ms = a.latency_ms or int((time.perf_counter() - t0) * 1000)
    print(json.dumps(a.to_dict(), indent=2, default=str) if args.json else show(a))
    return 0 if a.status == "answered" else 2


if __name__ == "__main__":
    sys.exit(main())
