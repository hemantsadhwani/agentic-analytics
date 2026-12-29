"""Messages that are orders about memory, not questions: remember, forget, set a default."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat import chat, memory, preferences
from agentic_reporting.agents.sales_chat.session.conversations import KEEP_DAYS, delete_thread, threads
from agentic_reporting.agents.sales_chat.session.past_questions import ASKED
from agentic_reporting.agents.sales_chat.session.records import Deps, TurnContext
from agentic_reporting.core.identity import User, owner_of
from agentic_reporting.core.store import StateStore


def _delete_kind(store: StateStore, owner: str, kind: str) -> int:
    """Delete everything of one kind the caller has. Returns how many."""
    n = 0
    while items := store.query(owner, kind, limit=200):
        gone = sum(store.delete(owner, kind, k) for k, _ in items)
        n += gone
        if not gone:            # nothing could be deleted: stop rather than loop
            break
    return n


def remembered(store: StateStore, owner: str) -> str:
    """The answer to "what do you remember?": terms, default scope, number of threads and past cases."""
    lines = [f"- {b['phrase']} = {b['target']} ({b['label']}; id term:{k})"
             for k, b in memory.terms(store, owner)]
    sc = preferences.scope(store, owner)
    n = len(store.query(owner, "thread", limit=200))
    asked = len(store.query(owner, ASKED, limit=200))
    out = ["Saved terms:", *(lines or ["- none"]), "Default scope: " + (
        "; ".join(f"{v['label']} = {v['value']}" for v in sc.values()) if sc else "none"),
        f"Past threads: {n}{'+' if n == 200 else ''}.",
        f"Past questions kept for suggestions: {asked}{'+' if asked == 200 else ''}.",
        f"Threads and past questions are deleted {KEEP_DAYS} days after you last use them.",
        *memory.past_cases(store, owner),
        "I remember only what you told me to. Say 'forget <term>' or 'forget everything'."]
    return "\n".join(out)


def forget_everything(store: StateStore, owner: str, keep_thread: str, cases: Any = None) -> str:
    """Real deletes: terms, default scope, past questions, every other thread, own past cases."""
    from agentic_reporting.agents.investigation.long import forget
    n_terms = _delete_kind(store, owner, memory.TERM)
    _delete_kind(store, owner, preferences.PREF)
    _delete_kind(store, owner, ASKED)
    n_threads = sum(delete_thread(store, owner, t) for t, _ in threads(store, owner)
                    if t != keep_thread)
    # Also while long investigations are off (ADR-0049): cases may be left from when they were on.
    n_cases = cases.forget(owner) if cases is not None else forget.everything(store, owner)
    past = f"{n_cases} past cases, " if n_cases or cases is not None else ""
    return (f"Done. Deleted {n_terms} saved terms, {past}your default scope, your past questions and "
            f"{n_threads} other threads. This thread stays until you start a new one. Your "
            "daily limits are not reset. Records of your investigations stay 90 days.")


def _memory_answer(status: chat.Status, message: str, text: str,
                   options: list[dict[str, Any]] | None = None) -> chat.ChatAnswer:
    """The answer to a memory or preference command: route ``memory``, no pipeline."""
    return chat.ChatAnswer(status, message, text, options=options or [], route="memory")


def command(user: User, message: str, deps: Deps,
            context: TurnContext) -> tuple[chat.ChatAnswer, dict[str, Any]] | None:
    """A memory or preference command, answered without the pipeline; else None."""
    owner = owner_of(user)
    g, idx = chat.knowledge(deps.db)
    last, at = context.last, context.at
    if last and last.get("pending") == "forget_all" and memory.YES_RE.match(message):
        text = forget_everything(deps.store, owner, context.thread, deps.cases)
        return _memory_answer("answered", message, text), {}
    if (pc := preferences.parse_command(message)) is not None:
        kind, what, value = pc
        if kind == "clear":
            text = preferences.clear_default(deps.store, owner, what, at)
            return _memory_answer("answered", message, text), {}
        ok, text = preferences.set_default(deps.store, owner, preferences.DefaultChoice(what, value), idx, at)
        return _memory_answer("answered" if ok else "refused", message, text), {}
    c = memory.parse_command(message)
    if c is None:
        return None
    if c.kind == "list":
        return _memory_answer("answered", message, remembered(deps.store, owner)), {}
    if c.kind == "forget_all":
        options = [{"label": "yes, forget everything", "rephrase": "yes"}]
        asked = memory.forget_all_ask(cases=deps.cases is not None)
        return _memory_answer("clarify", message, asked, options), {"pending": "forget_all"}
    if c.kind == "forget":
        text = memory.forget_term(deps.store, owner, c.phrase)
        return _memory_answer("answered", message, text), {}
    ok, text = memory.save_term(deps.store, owner, c, (g, idx), at)
    return _memory_answer("answered" if ok else "refused", message, text), {}
