"""The command line: one question in, the answer printed, an exit code that says what happened."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat.chat.pipeline import ask
from agentic_reporting.agents.sales_chat.chat.printing import render
from agentic_reporting.agents.sales_chat.chat.request import AskOptions
from agentic_reporting.agents.sales_chat.chat.wiring import (
    default_forecast_store,
    documents_for,
    forecasts_for,
    get_providers,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


DEFAULT_AUDIT = Path(".agentic_reporting") / "chat_audit.jsonl"
EXIT = {"answered": 0, "clarify": 2, "not_understood": 2, "refused": 3, "unavailable": 4,
        "limited": 5}


def main(argv: list[str] | None = None) -> int:
    """Ask one question, print the answer, and return its exit code (``EXIT``)."""
    ap = argparse.ArgumentParser(description="Ask the analytics chatbot one question.")
    ap.add_argument("question")
    ap.add_argument("--db", required=True)
    ap.add_argument("--provider", default="fake",
                    help="fake (golden questions only) | bedrock-converse | ollama")
    ap.add_argument("--metric", help="answer a clarifying question: the governed metric to use")
    ap.add_argument("--json", action="store_true", help="print the answer as JSON")
    ap.add_argument("--audit", default=str(DEFAULT_AUDIT), help="audit log ('' to disable)")
    ap.add_argument("--docs", default="retrieve", choices=["retrieve", "all", "off"],
                    help="documents route: hybrid retrieval (default), the whole corpus in the "
                         "prompt (baseline), or off")
    ap.add_argument("--embedder", default="fake", help="fake | titan | cohere | cohere-multilingual")
    ap.add_argument("--forecast-store", default=default_forecast_store(),
                    help="forecast store for forecast questions (default: $FORECAST_STORE, else "
                         "forecasting/out/forecast_store.sqlite if it exists; 'off' to disable)")
    ap.add_argument("--user", help="ask as this user, in a thread (default: $REPORT_USER; none: "
                                   "stateless). Claimed, not verified (ADR-0019)")
    ap.add_argument("--role", help="the user's roles, comma separated (default: $REPORT_ROLES)")
    ap.add_argument("--thread", help="continue this thread of yours (with --user)")
    ap.add_argument("--new-thread", action="store_true",
                    help="start a new thread (the default when --thread is not given)")
    ap.add_argument("--state", help="state store URL (default: $STATE_STORE, else a local "
                                    "SQLite file)")
    args = ap.parse_args(argv)
    import os
    user_id = args.user or os.environ.get("REPORT_USER")
    if user_id and args.metric:
        ap.error("--metric is for the stateless path; in a thread, reply with the option number")
    if args.thread and args.new_thread:
        ap.error("give --thread or --new-thread, not both")
    sql_p, ans_p = get_providers(args.provider, args.db)
    if args.provider == "fake":
        from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
        doc_p: Any = FakeRagProvider()
    else:
        doc_p = sql_p
    docs = documents_for(args.db, args.docs, doc_p, args.embedder)
    if user_id:
        from agentic_reporting.agents.sales_chat import session
        routes = session.Routes(sql_p, ans_p, docs, forecasts_for(args.forecast_store, args.provider, sql_p))
        return session.cli_turn(args, user_id, routes)
    options = AskOptions(metric=args.metric, audit=Path(args.audit) if args.audit else None,
                         documents=docs,
                         forecasts=forecasts_for(args.forecast_store, args.provider, sql_p))
    a = ask(args.question, args.db, sql_p, ans_p, options=options)
    print(json.dumps(a.to_dict(), indent=2, default=str) if args.json else render(a))
    return EXIT[a.status]
