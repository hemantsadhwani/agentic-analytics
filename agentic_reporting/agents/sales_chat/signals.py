"""What code noticed about one chat answer, kept as feedback (ADR-0056).

    signals.keep(answer, seen, ops.record(store, seen, ...))     # after every answer
    signals.keep_correction(message, last_turn, owner)           # "no, I meant ..."

The answer says it all itself: its status, its check, whether its query was repaired. A signal holds a
code for the reason and never a word of the question or of the answer.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from agentic_reporting.agents.sales_chat.chat import ChatAnswer
from agentic_reporting.agents.sales_chat.corrections import is_correction
from agentic_reporting.core import feedback, ops
from agentic_reporting.core.feedback_record import Signal, Subject
from agentic_reporting.core.store import store_from_env

BY_CODE = "system:chat"
# Which key of an answer's check names which fault; the first one found is the reason.
CHECK_FAULTS = (("wrong_period", "wrong_period"), ("ungrounded", "no_source"),
                ("unsupported", "wrong_number"))
# What an investigation says about a part that a limit cut off (limits.py, graph.py in investigation/).
CUT_OFF_BY = (("model calls used", "calls"), (" spent", "usd"))


class Noticed(NamedTuple):
    """One signal about an answer, and its reason."""
    signal: Signal
    reason: str | None = None


def keep(answer: ChatAnswer, seen: dict[str, Any], ops_key: str | None) -> None:
    """Keep every signal of ``answer``. ``seen`` is what ``metrics.answering`` yielded; ``ops_key`` names
    the answer when it has no trace. Without a state store there is no key and nothing is kept."""
    if ops_key is None:
        return
    origin = ops.origin_of(seen)
    subject = Subject(kind="answer", id=origin["trace_id"] or ops_key)
    for signal, reason in signals_of(answer):
        feedback.note(signal, reason, subject, BY_CODE, origin)


def keep_correction(message: str, last: dict[str, Any] | None, owner: str) -> None:
    """Keep "no, I meant ..." as a signal about the answer before it. ``last`` is the thread's last turn."""
    trace_id, store = (last or {}).get("trace_id"), store_from_env()
    if store is None or not trace_id or not is_correction(message):
        return
    origin = ops.origin(store, trace_id)
    if origin is not None:
        feedback.note("correction", None, Subject(kind="answer", id=trace_id), owner, origin)


def signals_of(answer: ChatAnswer) -> list[Noticed]:
    """What code noticed: a refusal or a limit, else a failed check, a repair, parts cut off."""
    if answer.status == "limited":
        return [Noticed("limit_hit")]
    if answer.status in ("refused", "not_understood"):
        return [Noticed("refused", _why_refused(answer))]
    if answer.status != "answered":
        return []
    cut_off = [Noticed("limit_hit", reason) for reason in _cut_off(answer)]
    return [*_failed_check(answer, bool(cut_off)), *_repair(answer), *cut_off]


def _why_refused(answer: ChatAnswer) -> str:
    if (answer.check or {}).get("guard"):
        return "unsafe_text"
    if answer.status == "not_understood":
        return "no_data" if answer.route == "documents" else "not_understood"
    return "no_data" if answer.route == "forecast" else "not_allowed"


def _failed_check(answer: ChatAnswer, was_cut_off: bool) -> list[Noticed]:
    check = answer.check or {}
    if check.get("ok") is False:
        return [Noticed("check_failed", _fault(check))]
    # Code wrote the summary because no text of the model passed its check.
    if answer.route == "investigate" and answer.answer_mode == "code" and not was_cut_off:
        return [Noticed("check_failed")]
    return []


def _fault(check: dict[str, Any]) -> str | None:
    for key, reason in CHECK_FAULTS:
        if check.get(key):
            return reason
    return None


def _repair(answer: ChatAnswer) -> list[Noticed]:
    if answer.sql_repaired or (answer.tool or {}).get("repaired"):
        return [Noticed("repair_used", "wrong_query")]
    return []


def _cut_off(answer: ChatAnswer) -> list[str]:
    """The limits that cut off a part of an investigation, each once."""
    return sorted({_limit_in(note) for note in (answer.investigation or {}).get("unfinished") or []})


def _limit_in(note: str) -> str:
    for words, reason in CUT_OFF_BY:
        if words in note:
            return reason
    return "deadline"
