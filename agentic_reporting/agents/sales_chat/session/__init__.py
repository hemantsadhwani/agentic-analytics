"""One user's turn in a conversation: limits, thread, memory, rewrite, then the shared pipeline.

    from agentic_reporting.agents.sales_chat.session import Deps, ask_as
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
3. **Memory and preference commands** ("remember ...", "set my default ...") never reach the pipeline.
4. **Rewrite**: saved terms, then follow-up carry-over, then the default scope. Each step that
   changes the question adds one plain sentence to ``rewrites``.
5. **Ask** the standalone question. The rewrites go first in the answer's assumptions.
6. **Save** the turn (small: no rows, the SQL's sha256 only) and write the audit line with
   the user, thread, turn and raw message. A thread is deleted ``KEEP_DAYS`` after its last use.

    python -m agentic_reporting.agents.sales_chat.session threads --user asha
    python -m agentic_reporting.agents.sales_chat.session show <thread> --user asha
    python -m agentic_reporting.agents.sales_chat.session memory --user asha
    python -m agentic_reporting.agents.sales_chat.session forget <term|default_scope|thread id> --user asha
"""

from agentic_reporting.agents.sales_chat.session.cli import Routes, cli_turn, main
from agentic_reporting.agents.sales_chat.session.commands import forget_everything, remembered
from agentic_reporting.agents.sales_chat.session.conversations import (
    NO_THREAD,
    delete_thread,
    get_thread,
    threads,
    turn_key,
)
from agentic_reporting.agents.sales_chat.session.records import Deps, Turn
from agentic_reporting.agents.sales_chat.session.turn import ask_as
from agentic_reporting.core.chat_limits import Limits

__all__ = [
    "Deps", "Limits", "NO_THREAD", "Routes", "Turn", "ask_as", "cli_turn", "delete_thread",
    "forget_everything", "get_thread", "main", "remembered", "threads", "turn_key",
]
