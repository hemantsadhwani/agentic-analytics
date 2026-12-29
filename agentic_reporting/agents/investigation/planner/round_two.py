"""Round 2: the model names what to look at next; code checks it and adds what the playbook asks for."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.investigation.planner.asks import (
    REWORDED,
    ask_problems,
    cause_ask_problems,
    scope_lines,
    standard_ask,
)
from agentic_reporting.agents.investigation.planner.available import availability
from agentic_reporting.agents.investigation.planner.model_call import ModelAsk, ask_model
from agentic_reporting.agents.investigation.planner.moved_parts import Mover, movers
from agentic_reporting.agents.investigation.planner.round_two_tasks import (
    _round2_task,
    round2_minimum,
    standard_follow_up,
)
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Task, follow_up_model
from agentic_reporting.core import progress

FOLLOW_TOKENS = 600


def follow_up(run: Run, found: list[Found]) -> tuple[list[Task], str, list[str]]:
    """Round 2: ``(tasks, source, notes)``; source is ``model``, ``repaired``, ``standard``
    or ``none``. Code adds the playbook's round-2 minimum the model did not ask for
    (``round2_minimum``: what was recorded about the parts that moved is always looked for;
    with a knowledge graph, what belongs to the biggest mover it can expand)."""
    top = movers(run, found)
    if not top or run.caps.follow_up_tasks == 0:
        return [], "none", ["no second round: no checked part moved with the total"]
    avail = availability(run, 2)
    schema = follow_up_model([m.label for m in top])
    system = run.pb.prompt("follow_up", max_tasks=run.caps.follow_up_tasks,
                           catalogue=run.pb.catalogue())
    round1 = {" ".join(t.ask.lower().split()) for t in run.board.tasks.values() if t.round == 1}
    check = _FollowUpCheck(run, {m.label: m for m in top}, avail, round1)
    user = _follow_up_message(run, found, top, avail)
    ask = ModelAsk("follow_up", system, user, schema, FOLLOW_TOKENS)
    with progress.stage("follow_up"):
        tasks, source, problems, rec = ask_model(run, ask, check)
    run.record["follow_up"] = {**rec, "source": source, "problems": problems}
    notes = []
    if tasks is None:
        tasks = standard_follow_up(run, top, avail)
        source = "standard"
        notes.append("second round by code rule: the follow-up model failed")
    added, more = round2_minimum(run, top, avail, tasks)
    tasks += added
    notes += more
    for t in tasks:
        t.id = run.new_id()
    return tasks, source, notes


def finding_digest(found: list[Found]) -> list[str]:
    """What round 2 may read: code-written lines; for documents only the sources' titles and
    ids (their text never crosses into a prompt)."""
    out = []
    for f in found:
        w = f.wire
        if w.agent == "documents":
            src = "; ".join(f"[{s.id}] {s.title}" for s in w.sources) or "nothing found"
            out.append(f"{w.title} ({w.status}): {src}")
        else:
            out.append(f"{w.title} ({w.status}" + (", checked" if w.checked else "") + ")")
            out += [f"  {line}" for line in w.lines[:6]]
    return out


def _follow_up_message(run: Run, found: list[Found], top: list[Mover],
                       avail: dict[str, str]) -> str:
    """The follow-up model's user message: the question, the scope, round 1's findings (code's
    lines), the movers and what is available."""
    mover_lines = [f"- {m.label}; {m.cut.replace('_', ' ')}"
                   + ("; from a drill-down: documents or relationships only" if m.nested else "")
                   for m in top]
    return "\n".join([f"QUESTION: {run.question}", "SCOPE (resolved by code):",
                      *[f"- {x}" for x in scope_lines(run)], "FINDINGS (written by code):",
                      *finding_digest(found),
                      "MOVERS (name; the cut it is a part of; share of the whole change):",
                      *mover_lines, "AVAILABLE:",
                      *[f"- {a}: {v}" for a, v in avail.items()], "",
                      "Return the follow-up as JSON only."])


@dataclass
class _FollowUpCheck:
    """``ask_model``'s check of the follow-up model's tasks. Its second call checks the repair:
    a cause word still in an ask is then replaced by the catalogue's ask (``REWORDED``)."""
    run: Run
    movers: dict[str, Mover]                 # label -> mover
    avail: dict[str, str]
    round1: set[str]                         # round 1's asks, normalised
    calls: int = 0

    def __call__(self, p: Any) -> tuple[list[Task], list[str]]:
        """The model's tasks that can run, and the problems to quote in a repair."""
        self.calls += 1
        problems: list[str] = []
        out: list[Task] = []
        seen: set[tuple[str, str]] = set()
        for x in p.tasks:
            reword = self._cause_words(x, problems)
            problems += ask_problems(x.ask, self.run, set(self.movers))
            if " ".join(x.ask.lower().split()) in self.round1:
                problems.append(f"the ask {x.ask[:60]!r} repeats a first-round task word for "
                                "word: ask for something the first round did not measure")
            if (x.agent, x.mover) in seen:
                problems.append(f"{x.agent} on {x.mover} is listed twice")
                continue
            seen.add((x.agent, x.mover))
            t, why = _round2_task(self.run, x.agent, x.ask, self.movers[x.mover], self.avail)
            if t is None:
                problems.append(f"{x.agent} on {x.mover} cannot run: {why}")
                continue
            if reword:
                t.added_by = REWORDED
            out.append(t)
        if len(p.tasks) > self.run.caps.follow_up_tasks:
            problems.append(f"at most {self.run.caps.follow_up_tasks} tasks")
        return out, problems

    def _cause_words(self, x: Any, problems: list[str]) -> bool:
        """A cause word in the ask: quoted on the first call, replaced on the repair. True when
        the ask was replaced."""
        causes = cause_ask_problems(x.ask, self.run)
        if not causes:
            return False
        if self.calls == 1:
            problems += causes
            return False
        x.ask = standard_ask(self.run, x.agent, 2)
        return True
