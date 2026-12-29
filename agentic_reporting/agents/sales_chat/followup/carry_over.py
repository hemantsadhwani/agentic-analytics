"""The four rules in order, and the re-check that a rewrite holds exactly what was meant."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.sales_chat.chat import ChatAnswer
from agentic_reporting.agents.sales_chat.followup.changes import (
    CUE_RE,
    change_metric,
    change_slots,
    metric_shaped,
    slot_shaped,
)
from agentic_reporting.agents.sales_chat.followup.options import pick_option
from agentic_reporting.agents.sales_chat.followup.slots import Slots, parse

CANNOT = "I could not carry your last question over. Please ask the full question."


@dataclass
class FollowUp:
    """The result: the question to ask, or (``clarify``) an answer that asks back instead."""
    standalone: str
    metric: str | None = None         # a metric chosen from options; passed to chat.ask
    rule: str = "new"                 # option | slot | metric | new | cannot
    note: str = ""                    # one plain sentence for the user's "rewrites"
    clarify: ChatAnswer | None = None


def expected_key(values: list[tuple[str, str]], kind: str | None, time: str | None,
                 metric: str | None, ambiguous: str | None) -> tuple[Any, ...]:
    """The slots a rewrite must hold, in the form ``Slots.key`` gives them."""
    return (sorted(values), kind, time, metric, ambiguous)


def recheck(new: str, g: Any, idx: Any, want: tuple[Any, ...], metric: str | None) -> bool:
    """Parse the rewrite again: it must hold exactly the intended slots, nothing else."""
    ns = parse(new, g, idx, metric)
    return ns is not None and ns.key() == want


def cannot(message: str, prev: str) -> FollowUp:
    """Rule 2d: nothing is carried over, and the bot asks for the full question."""
    ans = ChatAnswer("clarify", message, CANNOT, options=[
        {"label": f"edit your last question: {prev}", "rephrase": prev}])
    return FollowUp(message, rule="cannot", clarify=ans,
                    note="Your message looked like a follow-up, but it could not be carried "
                         "over safely, so nothing was asked.")


@dataclass(frozen=True)
class _Message:
    """The user's new message, its slots, and its follow-up shape: slots only (2b), or the
    span of a new metric (2c)."""
    text: str
    slots: Slots
    is_slot_shaped: bool
    metric_span: tuple[int, int] | None


def _picked_option(message: str, last: dict[str, Any], g: Any) -> FollowUp | None:
    """Rule 2a: the option the message picks from the last answer's options, or None."""
    i = pick_option(message, last["options"], g)
    if i is None:
        return None
    o = last["options"][i]
    note = f"You picked option {i + 1}: {o['label']}."
    if "rephrase" in o:
        return FollowUp(o["rephrase"], rule="option", note=note)
    return FollowUp(last["standalone"], metric=o["metric"], rule="option", note=note)


def _carry_over(msg: _Message, last: dict[str, Any], g: Any, idx: Any) -> FollowUp | None:
    """Rules 2b and 2c on an answered question: the rewrite, if it parses back to exactly the
    intended slots; else None."""
    prev = last["standalone"]
    choice = last.get("metric_choice")
    ps = parse(prev, g, idx, choice)
    if ps is None:
        return None
    ms = msg.slots
    if msg.is_slot_shaped:
        new = change_slots(prev, ps, msg.text, ms)
        if new and recheck(new, g, idx, _want_slots(ps, ms), choice):
            return FollowUp(new, metric=choice, rule="slot", note=_said(prev, ms))
        return None
    if msg.metric_span and (ps.metric or ps.ambiguous):
        new = change_metric(prev, ps, msg.text, msg.metric_span)
        want = expected_key([(m.column, m.value) for m in ps.values], ps.time_kind,
                            ps.time, ms.metric, ms.ambiguous)
        if new and recheck(new, g, idx, want, None):
            return FollowUp(new, rule="metric", note=f'Carried over your last question '
                            f'("{prev}") with the measure changed.')
    return None


def rewrite(message: str, last: dict[str, Any] | None, g: Any, idx: Any) -> FollowUp:
    """Apply rules 2a to 2d. ``last``: the thread's last stored turn, or None."""
    if not last or not last.get("standalone"):
        return FollowUp(message)
    prev, status = last["standalone"], last.get("status")
    if status in ("clarify", "not_understood") and last.get("options"):
        picked = _picked_option(message, last, g)
        if picked is not None:
            return picked
    ms = parse(message, g, idx)
    if ms is None:
        return FollowUp(message)
    msg = _Message(message, ms, slot_shaped(message, ms), metric_shaped(message, ms))
    if status == "answered" and (msg.is_slot_shaped or msg.metric_span):
        carried = _carry_over(msg, last, g, idx)
        if carried is not None:
            return carried
    looks = bool(CUE_RE.match(message)) and ms.metric is None and ms.ambiguous is None
    if msg.is_slot_shaped or msg.metric_span or looks:
        return cannot(message, prev)
    return FollowUp(message)


def _want_slots(ps: Slots, ms: Slots) -> tuple[Any, ...]:
    """What the 2b rewrite must contain: the last question's slots with the message's in."""
    want = [(m.column, m.value) for m in ps.values]
    for m in ms.values:
        same = [i for i, (c, _) in enumerate(want) if c == m.column]
        if same:
            want[same[0]] = (m.column, m.value)
        else:
            want.append((m.column, m.value))
    kind, time = (ms.time_kind, ms.time) if ms.time else (ps.time_kind, ps.time)
    return expected_key(want, kind, time, ps.metric, ps.ambiguous)


def _said(prev: str, ms: Slots) -> str:
    """One sentence for the user: the last question, and what the message changed in it."""
    parts = [f"{m.label} {m.value}" for m in ms.values] + (
        [f"the period '{ms.time}'"] if ms.time else [])
    return f'Carried over your last question ("{prev}") with {" and ".join(parts)} from your message.'
