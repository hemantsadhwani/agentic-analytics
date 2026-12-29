"""The command line: one turn printed, and a person's own threads, saved terms and default."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_reporting.agents.sales_chat import chat, memory, preferences
from agentic_reporting.agents.sales_chat.session.commands import remembered
from agentic_reporting.agents.sales_chat.session.conversations import (
    NO_THREAD,
    delete_thread,
    get_thread,
    threads,
    turn_key,
)
from agentic_reporting.agents.sales_chat.session.records import Deps
from agentic_reporting.agents.sales_chat.session.turn import ask_as
from agentic_reporting.core.clock import iso_at
from agentic_reporting.core.identity import local_user, owner_of
from agentic_reporting.core.ratelimit import open_limiter
from agentic_reporting.core.store import StateStore, open_store

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


@dataclass(frozen=True)
class Routes:
    """The models and routes a command-line turn asks through."""

    sql_provider: Any
    answer_provider: Any
    documents: Any = None
    forecasts: Any = None


def cli_turn(args: Any, user_id: str, routes: Routes) -> int:
    """``python -m agentic_reporting.agents.sales_chat.chat --user asha ...``: one turn, printed."""
    from agentic_reporting.data.embeddings import get_embedder
    user = local_user(user_id, args.role)
    deps = Deps(args.db, routes.sql_provider, routes.answer_provider, open_store(args.state), open_limiter(),
                documents=routes.documents, forecasts=routes.forecasts, embedder=get_embedder(args.embedder),
                audit=Path(args.audit) if args.audit else None)
    t = ask_as(user, args.question, deps, thread=None if args.new_thread else args.thread)
    if args.json:
        print(json.dumps(t.to_dict(), indent=2, default=str))
    else:
        print(f"thread {t.thread or '-'} · turn {t.turn} · user {user.user_id}")
        print(chat.render(t.answer))
        if t.answer.options:
            print(f"   (in this thread, reply with an option's number: --thread {t.thread} \"1\")")
    return chat.EXIT[t.status]


def _print_threads(store: StateStore, owner: str) -> int:
    """``threads``: one line per thread of the user's, newest first."""
    for tid, b in threads(store, owner):
        print(f"{tid}  {b['updated_at']}  {b['turns']:>2} turns  {b['title']}")
    return 0


def _print_thread(store: StateStore, owner: str, thread: str) -> int:
    """``show``: every turn of one thread; 1 when the user has no such thread."""
    body = get_thread(store, owner, thread)
    if body is None:
        print(NO_THREAD)
        return 1
    for n in range(1, int(body["turns"]) + 1):
        tb = store.get(owner, "turn", turn_key(thread, n))
        if tb is None:              # expired
            continue
        print(f"[{n}] you: {tb.get('message')}")
        if tb.get("standalone") != tb.get("message"):
            print(f"    read as: {tb.get('standalone')}")
        print(f"    [{tb.get('status')}] {tb.get('text')}")
    return 0


def _print_prefs(store: StateStore, owner: str) -> int:
    """``prefs``: the user's default scope, if any."""
    sc = preferences.scope(store, owner)
    print("\n".join(f"default scope: {v['label']} = {v['value']}" for v in sc.values())
          or "no preferences")
    return 0


def _forget(store: StateStore, owner: str, ident: str) -> int:
    """``forget``: a saved term (``term:<id>``), the default scope, or a thread."""
    if ident.startswith("term:"):
        print(memory.forget_term(store, owner, ident[5:]))
    elif ident == preferences.DEFAULT_SCOPE:
        print(preferences.clear_default(store, owner, "", iso_at(time.time())))
    else:
        print("Deleted." if delete_thread(store, owner, ident) else NO_THREAD)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Show or forget what the store holds for one person; returns the exit code."""
    ap = argparse.ArgumentParser(description="Your own threads, saved terms and default scope.")
    ap.add_argument("what", choices=["threads", "show", "memory", "prefs", "forget"])
    ap.add_argument("id", nargs="?", help="show: a thread id; forget: a term id (term:mtb), "
                                          "default_scope, or a thread id")
    ap.add_argument("--user", help="default: $REPORT_USER, else the login name (claimed)")
    ap.add_argument("--state", help="state store URL (default: $STATE_STORE, else SQLite)")
    args = ap.parse_args(argv)
    user = local_user(args.user)
    owner, store = owner_of(user), open_store(args.state)
    if args.what == "threads":
        return _print_threads(store, owner)
    if args.what == "show":
        return _print_thread(store, owner, args.id or "")
    if args.what == "memory":
        print(remembered(store, owner))
        return 0
    if args.what == "prefs":
        return _print_prefs(store, owner)
    return _forget(store, owner, args.id or "")
