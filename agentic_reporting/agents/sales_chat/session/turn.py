"""``ask_as``: one turn, from the limits to the saved thread."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from agentic_reporting.agents.sales_chat import answer_cache, chat, followup, memory, preferences, signals
from agentic_reporting.agents.sales_chat.session.commands import command
from agentic_reporting.agents.sales_chat.session.conversations import NO_THREAD, expiry, get_thread, turn_key
from agentic_reporting.agents.sales_chat.session.past_questions import asked_before, remember_asked
from agentic_reporting.agents.sales_chat.session.records import Deps, Turn, TurnContext
from agentic_reporting.core import progress, tracing
from agentic_reporting.core.chat_limits import charge, check_limits
from agentic_reporting.core.clock import iso_at
from agentic_reporting.core.identity import User, owner_of

MAX_TURNS = 50                # turns in one thread; then "start a new thread"
TITLE_CHARS = 80
TEXT_CHARS = 2000             # answer text kept in a turn (rows are never kept)


def ask_as(user: User, message: str, deps: Deps, *, thread: str | None = None) -> Turn:
    """One turn for ``user`` (steps in the module docstring)."""
    owner = owner_of(user)
    now = deps.clock()
    at = iso_at(now)
    audit = chat.AuditLog(deps.audit)
    # 1. limits
    if (why := check_limits(owner, deps, now)) is not None:
        a = chat.ChatAnswer("limited", message, why)
        audit.write(a, _audit_extra(user, thread, 0, message))
        return Turn(a, thread, 0, message)
    # 2. thread
    if thread is None:
        thread = uuid.uuid4().hex
        tbody: dict[str, Any] = {"title": " ".join(message.split())[:TITLE_CHARS],
                                 "created_at": at, "updated_at": at, "turns": 0}
    elif (found := get_thread(deps.store, owner, thread)) is None:
        a = chat.ChatAnswer("refused", message, NO_THREAD)
        audit.write(a, _audit_extra(user, None, 0, message))
        return Turn(a, None, 0, message)
    else:
        tbody = found
    n = int(tbody["turns"]) + 1
    if n > MAX_TURNS:
        a = chat.ChatAnswer("refused", message, f"This thread has {MAX_TURNS} turns, the most "
                            "one thread keeps. Please start a new thread.")
        audit.write(a, _audit_extra(user, thread, 0, message))
        return Turn(a, thread, 0, message)
    last = deps.store.get(owner, "turn", turn_key(thread, n - 1)) if n > 1 else None
    extra_body: dict[str, Any] = {}
    # 3. memory and preference commands
    if (cmd := command(user, message, deps, TurnContext(thread, last, at))) is not None:
        ans, extra_body = cmd
        t = Turn(ans, thread, n, message)
        audit.write(ans, _audit_extra(user, thread, n, message))
    else:
        signals.keep_correction(message, last, owner)
        t = _ask_turn(user, message, deps, TurnContext(thread, last, at), n)     # 4. rewrite, 5. ask
    charge(owner, deps, now, t.answer.cost_usd)
    # 6. save the turn and the thread
    deps.store.put(owner, "turn", turn_key(thread, n), _turn_body(t, message, at, extra_body), expiry(now))
    tbody.update(turns=n, updated_at=at)
    deps.store.put(owner, "thread", thread, tbody, expiry(now))
    return t


def _ask_turn(user: User, message: str, deps: Deps, context: TurnContext, n: int) -> Turn:
    """Steps 4 and 5: the message as one standalone question, asked like anybody's."""
    owner, extra = owner_of(user), _audit_extra(user, context.thread, n, message)
    with progress.stage("rewrite"):
        fu, notes, used = rewrite(user, message, deps, context.last)
    standalone = message
    if fu.clarify is not None:
        ans = fu.clarify
        chat.AuditLog(deps.audit).write(ans, extra)
    else:
        options = chat.AskOptions(metric=fu.metric, audit=deps.audit, documents=deps.documents,
                                  forecasts=deps.forecasts, graph=deps.graph, reader=deps.reader,
                                  investigator=deps.investigator, readers=user.groups,
                                  audit_extra=extra)
        ans = (answer_cache if fu.standalone == message else chat).ask(
            fu.standalone, deps.db, deps.sql_provider, deps.answer_provider, options=options)
        standalone = fu.standalone
    lead = [f'Read as: "{standalone}"'] if standalone != message else []
    ans.assumptions = lead + notes + ans.assumptions
    if deps.embedder is not None and ans.status == "not_understood":
        ans.options += asked_before(deps, owner, message)
    if deps.embedder is not None and ans.status == "answered":
        remember_asked(deps, owner, standalone, context.at)
    return Turn(ans, context.thread, n, standalone, notes, used, fu.metric)


def rewrite(user: User, message: str, deps: Deps, last: dict[str, Any] | None
            ) -> tuple[followup.FollowUp, list[str], list[str]]:
    """Saved terms, then follow-up, then the default scope. Returns (result, rewrites, used)."""
    owner = owner_of(user)
    g, idx = chat.knowledge(deps.db)
    text, notes, used = memory.apply_terms(deps.store, owner, message, g)
    # A command turn ("remember ...") is not a question: there is nothing to carry over.
    question = last if last and last.get("route") != "memory" else None
    fu = followup.rewrite(text, question, g, idx)
    if fu.note:
        notes.append(fu.note)
    if fu.clarify is None:
        sc = preferences.scope(deps.store, owner)
        fu.standalone, more, ids = preferences.apply_default(fu.standalone, sc, g, idx, fu.metric)
        notes += more
        used += ids
    return fu, notes, used


def _audit_extra(user: User, thread: str | None, n: int, message: str) -> dict[str, Any]:
    return {"user": user.user_id, "thread": thread, "turn": n, "message": message}


def _turn_body(t: Turn, message: str, at: str, extra: dict[str, Any]) -> dict[str, Any]:
    a = t.answer
    return {"at": at, "message": message, "standalone": t.standalone, "status": a.status,
            "route": a.route, "text": a.text[:TEXT_CHARS],
            "metric": (a.metric or {}).get("name"), "metric_choice": t.metric_choice,
            "filters": a.filters, "time_range": a.time_range, "options": a.options,
            "rewrites": t.rewrites, "memory_used": t.memory_used, "trace_id": tracing.last_trace_id(),
            "sql_sha256": hashlib.sha256(a.sql.encode("utf-8")).hexdigest() if a.sql else None,
            **extra}
