"""What an ask may say: plain words, no number, no cause. An ask is one task's request to one agent."""

from __future__ import annotations

import re

from agentic_reporting.agents.investigation.lines import nice
from agentic_reporting.agents.investigation.run import Run

MAX_ASK = 160
_DIGITS_RE = re.compile(r"\d[\d,.]*")
REWORDED = "ask reworded by the playbook rule"


def scope_lines(run: Run) -> list[str]:
    """The metric, the filters and the two periods as lines a model reads."""
    s, pp = run.scope, run.periods
    out = [f"metric: {s.metric_label}"]
    out += [f"filter: {f.label} = {', '.join(f.values)}" for f in s.filters]
    out += [f"period A (earlier): {nice(pp.a)}", f"period B (later): {nice(pp.b)}"]
    if run.named_cuts:
        out.append("the question names the split: " + ", ".join(run.named_cuts))
    return out


def _years(run: Run) -> set[str]:
    return {d[:4] for d in (run.periods.a.start, run.periods.a.end, run.periods.b.start,
                            run.periods.b.end)}


def ask_problems(ask: str, run: Run, names: set[str] | None = None) -> list[str]:
    """An ask is plain words: not empty, not long, and no number (a year of the periods and
    a digit inside a name from the data are allowed)."""
    a = ask.strip()
    if not a:
        return ["an ask is empty"]
    out = [f"the ask {a[:60]!r} is longer than {MAX_ASK} characters"] if len(a) > MAX_ASK else []
    masked = a
    for n in sorted(names or set(), key=len, reverse=True):
        masked = re.sub(re.escape(n), " ", masked, flags=re.I)
    bad = [m.group(0) for m in _DIGITS_RE.finditer(masked)
           if m.group(0).rstrip(".,") not in _years(run) and not re.fullmatch(r"q?[1-4]", m.group(0))]
    if bad:
        out.append(f"the ask {a[:60]!r} holds numbers {bad}: asks are plain words, code adds "
                   "every number")
    return out


def cause_ask_problems(ask: str, run: Run) -> list[str]:
    """An ask is shown on the plan, and the product never states a cause: a cause word in it is
    a problem (``rules.yaml`` ``cause_words``, whole words, any case)."""
    found = [w for w in run.pb.rules.cause_words if re.search(rf"(?i)\b{re.escape(w)}\b", ask)]
    return [f"the ask {ask[:60]!r} states a cause ('{w}'): ask where the change sits or what "
            "was recorded, never what drove or caused it" for w in found]


def standard_ask(run: Run, agent: str, round_: int) -> str:
    """The catalogue's standard ask for ``agent``: the standard plan's (round 1) or the
    standard follow-up's (round 2), else the other one's."""
    first, second = ((run.pb.agents.standard_plan, run.pb.agents.standard_follow_up)
                     if round_ == 1 else
                     (run.pb.agents.standard_follow_up, run.pb.agents.standard_plan))
    return next((s.ask for s in [*first, *second] if s.agent == agent),
                "Where does the change sit?")
