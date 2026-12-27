"""One user's turn in a conversation: limits, thread, memory, rewrite, then the shared pipeline.

    from agentic_reporting.session import Deps, ask_as
    t = ask_as(User("asha"), "What were sales in Canada last month?", deps)
    t = ask_as(User("asha"), "and France?", deps, thread=t.thread)
    t.standalone   # "What were sales in France last month?"  ← what was really asked

**The one design rule** (ADR-0021, ADR-0022): everything personal becomes a visible rewrite
of the question text. A saved term, a follow-up, a default scope: each is applied by code
that produces one standalone question. That question is asked through ``chat.ask`` exactly as
any user would ask it, and it is shown ("Read as: ..."). ``chat.ask`` never sees user state.
So the same standalone question gives everyone the same answer, the audit shows what was
asked, and one user's state cannot leak into another's answer. One thing does depend on who
asks: a restricted document is searched only for its readers (``AskOptions.readers``).

Steps of ``ask_as``, in order:

1. **Limits** (``chat_limits``): questions per minute, then calls and dollars per UTC day, for the
   person and for everybody signed in together. Over one: status ``limited``, no model call.
2. **Thread**: a new one, or the caller's own. Someone else's thread id gets exactly the same
   answer as a made-up one, so no one can probe for other users' threads.
3. **Memory and preference commands** ("remember ...", "forget ...", "set my default ...")
   are handled here. They never reach the pipeline.
4. **Rewrite**: saved terms, then follow-up carry-over, then the default scope. Each step that
   changes the question adds one plain sentence to ``rewrites``.
5. **Ask** the standalone question. The rewrites go first in the answer's assumptions.
6. **Save** the turn (small: no rows, the SQL's sha256 only) and write the audit line with
   the user, thread, turn and raw message. A thread is deleted ``KEEP_DAYS`` after its last use.

    python -m agentic_reporting.session threads --user asha
    python -m agentic_reporting.session show <thread> --user asha
    python -m agentic_reporting.session memory --user asha
    python -m agentic_reporting.session forget <term|default_scope|thread id> --user asha
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from agentic_reporting import answer_cache, chat, followup, memory, preferences, progress
from agentic_reporting.chat_limits import Limits, charge, check_limits
from agentic_reporting.identity import User, local_user, owner_of
from agentic_reporting.ratelimit import RateLimiter, open_limiter
from agentic_reporting.store import StateStore, open_store
from agentic_reporting.store.base import PutOptions

MAX_TURNS = 50                # turns in one thread; then "start a new thread"
TITLE_CHARS = 80
TEXT_CHARS = 2000             # answer text kept in a turn (rows are never kept)
KEEP_DAYS = 90                # a thread, its turns and past questions, counted from their last write
ASKED = "asked"               # past answered questions, for "you asked before"
ASKED_MIN_SIMILARITY = 0.6    # chosen for the fake embedder; no real model measured
ASKED_MAX = 2
NO_THREAD = ("There is no thread with that id among your threads. Leave out --thread (or "
             "use --new-thread) to start a new one.")
FORGET_ALL_ASK = ("This deletes your saved terms, your default scope, your past questions and "
                  "all your other threads. Reply 'yes' to confirm.")
NOT_REACHED = ("One part is not finished: I could not reach the words you explained to me, if there are any. "
               "They are kept with a scrambled code, not your name, and end by themselves after 90 days. "
               "To delete them sooner, say 'forget everything' again later.")


@dataclass
class Deps:
    """Everything a turn needs, built once per process."""
    db: str | Path
    sql_provider: Any
    answer_provider: Any
    store: StateStore
    limiter: RateLimiter
    documents: Any = None
    forecasts: Any = None
    graph: Any = None             # graph_chat.Graph: the knowledge graph route (ADR-0030)
    reader: Any = None            # reader.Reader: the tuned question reader (ADR-0032), or off
    investigator: Any = None      # investigate.Investigator (ADR-0035): set per turn, or off
    learner: Any = None           # learning.learner.Learner (ADR-0046), or off
    embedder: Any = None          # for "you asked before"; None switches it off
    cases: Any = None             # long_investigation.cases.Cases (ADR-0049), or off
    audit: Path | None = None
    limits: Limits = field(default_factory=Limits.from_env)
    budget: Any = None            # day_budget: the one dollar cap everybody shares, or none (a laptop)
    clock: Callable[[], float] = time.time


@dataclass
class Turn:
    """The answer, plus where it sits in the conversation and how the question was read."""
    answer: chat.ChatAnswer
    thread: str | None
    turn: int
    standalone: str
    rewrites: list[str] = field(default_factory=list)
    memory_used: list[str] = field(default_factory=list)
    metric_choice: str | None = None

    @property
    def status(self) -> str:
        return self.answer.status

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["answer"] = self.answer.to_dict()
        return d


# --- small helpers ------------------------------------------------------------------------

def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")


def _keep(now: float) -> PutOptions:
    """Conversations are deleted ``KEEP_DAYS`` after their last use; saved terms never are."""
    return PutOptions(expires_at=int(now) + KEEP_DAYS * 86400)


def turn_key(thread: str, n: int) -> str:
    return f"{thread}.{n:04d}"


def get_thread(store: StateStore, owner: str, thread: str) -> dict[str, Any] | None:
    """The caller's own thread, or None. A bad id is simply not found."""
    try:
        return store.get(owner, "thread", thread)
    except ValueError:
        return None


def threads(store: StateStore, owner: str) -> list[tuple[str, dict[str, Any]]]:
    """The caller's threads, newest update first (at most 200)."""
    items = store.query(owner, "thread", limit=200)
    return sorted(items, key=lambda kb: kb[1].get("updated_at", ""), reverse=True)


def delete_thread(store: StateStore, owner: str, thread: str) -> bool:
    body = get_thread(store, owner, thread)
    if body is None:
        return False
    for n in range(1, int(body.get("turns", 0)) + 1):
        store.delete(owner, "turn", turn_key(thread, n))
    return store.delete(owner, "thread", thread)


def _delete_kind(store: StateStore, owner: str, kind: str) -> int:
    n = 0
    while items := store.query(owner, kind, limit=200):
        gone = sum(store.delete(owner, kind, k) for k, _ in items)
        n += gone
        if not gone:            # nothing could be deleted: stop rather than loop
            break
    return n


# --- step 3: memory and preference commands ----------------------------------------------

def remembered(store: StateStore, owner: str) -> str:
    """The answer to "what do you remember?": terms, default scope, number of threads."""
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
        "I remember only what you told me to. Say 'forget <term>' or 'forget everything'."]
    return "\n".join(out)


def forget_everything(store: StateStore, owner: str, keep_thread: str, cases: Any = None) -> str:
    """Real deletes: terms, default scope, past questions, every other thread, own past cases."""
    from agentic_reporting.long_investigation import forget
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


@dataclass(frozen=True)
class TurnContext:
    """Where a message arrives: its thread, the thread's previous turn (None for the first) and
    the time, as an ISO string."""

    thread: str
    last: dict[str, Any] | None
    at: str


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
        if deps.learner is not None and not deps.learner.forget(user.user_id):
            text = f"{text.removeprefix('Done. ')} {NOT_REACHED}"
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
        return _memory_answer("clarify", message, FORGET_ALL_ASK, options), {"pending": "forget_all"}
    if c.kind == "forget":
        text = memory.forget_term(deps.store, owner, c.phrase)
        return _memory_answer("answered", message, text), {}
    ok, text = memory.save_term(deps.store, owner, c, (g, idx), at)
    return _memory_answer("answered" if ok else "refused", message, text), {}


# --- step 4 and 5: rewrite and ask -------------------------------------------------------

def _norm_q(q: str) -> str:
    return " ".join(q.lower().split())


def remember_asked(deps: Deps, owner: str, question: str, at: str) -> None:
    """Keep an answered standalone question for "you asked before" (repeats overwrite)."""
    vec = deps.embedder.embed([question], kind="query")[0]
    key = hashlib.sha256(_norm_q(question).encode("utf-8")).hexdigest()
    body = {"question": question, "at": at, "embedding": vec}
    deps.store.put(owner, ASKED, key, body, _keep(deps.clock()))


def asked_before(deps: Deps, owner: str, message: str) -> list[dict[str, Any]]:
    """Up to two of the caller's OWN past questions close to the message, as options."""
    vec = deps.embedder.embed([message], kind="query")[0]
    hits = deps.store.nearest(owner, ASKED, vec, k=ASKED_MAX)
    return [{"label": f"You asked before: {b['question']}", "rephrase": b["question"]}
            for _, b, sim in hits
            if sim >= ASKED_MIN_SIMILARITY and _norm_q(b["question"]) != _norm_q(message)]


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
            "rewrites": t.rewrites, "memory_used": t.memory_used,
            "sql_sha256": hashlib.sha256(a.sql.encode("utf-8")).hexdigest() if a.sql else None,
            **extra}


def _ask_turn(user: User, message: str, deps: Deps, context: TurnContext, n: int) -> Turn:
    """Steps 4 and 5: the message as one standalone question, asked like anybody's."""
    owner, extra = owner_of(user), _audit_extra(user, context.thread, n, message)
    with progress.stage("rewrite"):
        fu, notes, used = rewrite(user, message, deps, context.last)
    standalone = message
    if fu.clarify is not None:
        ans = fu.clarify
        chat._Audit(deps.audit).write(ans, extra)
    else:
        learned = deps.learner.names_for(user.user_id) if deps.learner is not None else None
        options = chat.AskOptions(metric=fu.metric, audit=deps.audit, documents=deps.documents,
                                  forecasts=deps.forecasts, graph=deps.graph, reader=deps.reader,
                                  investigator=deps.investigator, readers=user.groups,
                                  audit_extra=extra, learned=learned)
        ans = (answer_cache if fu.standalone == message else chat).ask(
            fu.standalone, deps.db, deps.sql_provider, deps.answer_provider, options=options)
        # With a learned name the question that was really asked is the one with the name put in.
        standalone = ans.question if ans.learned else fu.standalone
    lead = [f'Read as: "{standalone}"'] if standalone != message else []
    ans.assumptions = lead + notes + ans.assumptions
    if deps.embedder is not None and ans.status == "not_understood":
        ans.options += asked_before(deps, owner, message)
    if deps.embedder is not None and ans.status == "answered":
        remember_asked(deps, owner, standalone, context.at)
    return Turn(ans, context.thread, n, standalone, notes, used, fu.metric)


def _teach(user: User, message: str, deps: Deps, last: dict[str, Any] | None, t: Turn) -> dict[str, Any]:
    """What this turn says about words goes to the learning loop (ADR-0046); off: nothing. Returns
    what the next turn needs to know, kept in this person's own turn."""
    if deps.learner is None:
        return {}
    from agentic_reporting.learning.learner import WatchedTurn
    return deps.learner.watch_turn(user.user_id, WatchedTurn(message, t.standalone, t.answer, last))


def ask_as(user: User, message: str, deps: Deps, *, thread: str | None = None) -> Turn:
    """One turn for ``user`` (steps in the module docstring)."""
    owner = owner_of(user)
    now = deps.clock()
    at = _iso(now)
    audit = chat._Audit(deps.audit)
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
        t = _ask_turn(user, message, deps, TurnContext(thread, last, at), n)     # 4. rewrite, 5. ask
    extra_body = {**extra_body, **_teach(user, message, deps, last, t)}
    charge(owner, deps, now, t.answer.cost_usd)
    # 6. save the turn and the thread
    deps.store.put(owner, "turn", turn_key(thread, n), _turn_body(t, message, at, extra_body), _keep(now))
    tbody.update(turns=n, updated_at=at)
    deps.store.put(owner, "thread", thread, tbody, _keep(now))
    return t


# --- command line ------------------------------------------------------------------------

@dataclass(frozen=True)
class Routes:
    """The models and routes a command-line turn asks through."""

    sql_provider: Any
    answer_provider: Any
    documents: Any = None
    forecasts: Any = None


def cli_turn(args: Any, user_id: str, routes: Routes) -> int:
    """``python -m agentic_reporting.chat --user asha ...``: one turn, printed."""
    from agentic_reporting.embeddings import get_embedder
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
        print(preferences.clear_default(store, owner, "", _iso(time.time())))
    else:
        print("Deleted." if delete_thread(store, owner, ident) else NO_THREAD)
    return 0


def main(argv: list[str] | None = None) -> int:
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


if __name__ == "__main__":
    sys.exit(main())
