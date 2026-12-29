"""Step 6, in GitHub Actions: code decides whether a fix may become a pull request. No model decides here.

    gate = Gate(runner, "specs/metrics.yaml")
    before = gate.measure()                       # before the fix
    ...
    result = gate.judge(before, gate.measure_again(before), new_test_passes=True)
    result.passed, result.refused_for

**This is the only module of the team that opens the hidden set.** The writer and the fixer never get
it, and their next prompt never says what it holds: a fix that fails here is dropped, not tried again.
"""

from __future__ import annotations

from dataclasses import dataclass

from agentic_reporting.agents.improvement.cases import KNOWN, Case, read_cases, uses
from agentic_reporting.agents.improvement.records import GateResult, SetScore
from agentic_reporting.agents.improvement.run_cases import Outcome, Runner

HIDDEN = "eval/datasets/improvement/hidden"
MOST_CHANGE_PCT = 10.0


@dataclass(frozen=True)
class Measured:
    """The outcomes of both sets on one state of the files."""

    known: list[Outcome]
    hidden: list[Outcome]

    @property
    def cost_usd(self) -> float:
        """What the calls of both sets cost."""
        return sum(one.cost_usd for one in [*self.known, *self.hidden])

    @property
    def seconds(self) -> float:
        """How long the calls of both sets took, added up."""
        return sum(one.seconds for one in [*self.known, *self.hidden])


class Gate:
    """The known and the hidden cases of every agent that reads the file to be changed."""

    def __init__(self, runner: Runner, file: str) -> None:
        self.runner, self.file = runner, file
        agents = runner.desk.users_of(file)
        self._known, self._hidden = self._cases(KNOWN, agents), self._cases(HIDDEN, agents)

    def _cases(self, folder: str, agents: list[str]) -> list[Case]:
        return [case for agent in agents for case in read_cases(self.runner.desk.root / folder / agent)]

    def measure(self) -> Measured:
        """Both sets, run on the files as they are now."""
        return self._measured({one.id: one for one in self.runner.run([*self._known, *self._hidden])})

    def measure_again(self, before: Measured) -> Measured:
        """Both sets after a change. A case that does not read the changed file keeps its first outcome."""
        changed = [case for case in [*self._known, *self._hidden] if uses(case, self.file)]
        kept = {one.id: one for one in [*before.known, *before.hidden]}
        return self._measured(kept | {one.id: one for one in self.runner.run(changed)})

    def _measured(self, outcomes: dict[str, Outcome]) -> Measured:
        return Measured(known=[outcomes[case.id] for case in self._known],
                        hidden=[outcomes[case.id] for case in self._hidden])

    def judge(self, before: Measured, after: Measured, new_test_passes: bool) -> GateResult:
        """Compare the two measurements and name every reason to refuse the fix."""
        known, hidden = _score(before.known, after.known), _score(before.hidden, after.hidden)
        cost = _change_pct(before.cost_usd, after.cost_usd)
        seconds = _change_pct(before.seconds, after.seconds)
        checks = [("the new test does not pass", not new_test_passes),
                  ("a known case passed before and fails now", known.lost > 0),
                  ("the hidden set dropped", hidden.lost > 0),
                  ("the cost grew by more than 10%", cost > MOST_CHANGE_PCT),
                  ("the time grew by more than 10%", seconds > MOST_CHANGE_PCT)]
        refused_for = tuple(why for why, is_bad in checks if is_bad)
        return GateResult(new_test_passes=new_test_passes, known=known, hidden=hidden, cost_change_pct=cost,
                          seconds_change_pct=seconds, refused_for=refused_for)


def _score(before: list[Outcome], after: list[Outcome]) -> SetScore:
    passed_before = {one.id for one in before if one.passed}
    passed_after = {one.id for one in after if one.passed}
    return SetScore(cases=len(before), before=len(passed_before), after=len(passed_after),
                    lost=len(passed_before - passed_after))


def _change_pct(before: float, after: float) -> float:
    """The change in percent. Cases without a model call cost nothing before and after: no change."""
    if before == 0:
        return 0.0 if after == 0 else 100.0
    return round(100 * (after - before) / before, 1)
