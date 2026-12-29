"""The action agent's cases: does code pick the right ticket, and does the model open it well enough?

    python -m eval.action_eval --fake                                    # offline, $0, runs in the tests
    python -m eval.action_eval --provider bedrock-converse --model M     # real calls (cents); not in CI

The cases are in ``agentic_reporting/agents/action/evals/cases.json``. A case is right when

* code picked the ticket the file names, or none;
* the model's own draft passed the check (``draft_check.py``), with at most one repair;
* the ticket names what was sold and the month, and all six rules pass;
* what it says about the part with most of the change is true: its own units, "more than the whole change"
  only for a share over 100%, and nothing about a part without a name.

The share of right cases is the score; ``agent.yaml`` holds the pass mark. ``--fake`` runs every case with
five scripted writers: a good one; one whose first draft has an invented number or a cause word; and three
that never repair it. One of these writes the untrue sentence that a real model wrote on dev. The three must
end with code's own text, never with their words. That proves the graph and the check. It says nothing about
a real model.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from agentic_reporting.agents.action.propose import FACTS_MARKER, REPAIR_MARKER, TicketDraft, propose
from agentic_reporting.agents.action.rules import Today, check_rules
from agentic_reporting.core.agent_manifest import load_manifest
from agentic_reporting.core.prompts import agent_folder
from agentic_reporting.core.providers import LLMResponse, get_provider
from agentic_reporting.core.providers.base import Provider
from agentic_reporting.workflows.tower.records import PATHS, Case, ClearPart, Finding, Review, open_case
from agentic_reporting.workflows.tower.sighting import DataGap, Fact, RangeMiss, month_words

FOLDER = agent_folder("action")
CASES = FOLDER / "evals" / "cases.json"
OPENED = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
INVENTED = "4321"
REFUSED = "the draft was refused"


# --- the scripted writers ---------------------------------------------------------------------------

class GoodWriter:
    """Writes a correct title and opening from the facts in the message, as a good model should."""

    name, model = "fake", "fake-ticket"

    def complete(self, *, system: str, messages: list[dict[str, Any]], max_tokens: int,
                 schema: Any = None, cache_system: bool = True) -> LLMResponse:
        """One reply: a title and an opening."""
        message = messages[-1]["content"]
        brief = json.loads(message.split(f"{FACTS_MARKER}\n", 1)[1].split("\n", 1)[0])
        draft = self.spoil(self.draft(brief), repairing=REPAIR_MARKER in message)
        text = draft.model_dump_json()
        return LLMResponse(text=text, parsed=draft, provider=self.name, model=self.model,
                           input_tokens=(len(system) + len(message)) // 4, output_tokens=len(text) // 4,
                           cost_usd=0.0, structured_mode="native")

    def draft(self, brief: dict[str, Any]) -> TicketDraft:
        """What happened, in plain words."""
        return TicketDraft(title=brief["what_happened"], opening=f"{brief['what_happened']}.")

    def spoil(self, draft: TicketDraft, *, repairing: bool) -> TicketDraft:
        """What this writer gets wrong: nothing."""
        return draft


class CarelessWriter(GoodWriter):
    """Its first draft has an invented number and a cause word; the repair is right."""

    def spoil(self, draft: TicketDraft, *, repairing: bool) -> TicketDraft:
        """Wrong once."""
        wrong = TicketDraft(title=draft.title, opening=f"{INVENTED} units, because of rain.")
        return draft if repairing else wrong


class InventingWriter(GoodWriter):
    """It invents a number, also in the repair."""

    def spoil(self, draft: TicketDraft, *, repairing: bool) -> TicketDraft:
        """Wrong every time."""
        return TicketDraft(title=draft.title, opening=f"We lost {INVENTED} units.")


class CopyingWriter(GoodWriter):
    """It fills in the example sentence that the prompt once held, as Gemma did on dev on 29 Dec 2026."""

    def spoil(self, draft: TicketDraft, *, repairing: bool) -> TicketDraft:
        """Wrong every time, and no number in it is invented."""
        copied = "The colour split fell, more than the whole change. Please check what changed there."
        return TicketDraft(title=draft.title, opening=f"{draft.opening} {copied}")


class SilentWriter(GoodWriter):
    """It never gives a usable reply."""

    def complete(self, **_: Any) -> LLMResponse:
        """No reply that fits the shape."""
        raise ValueError("not JSON")


# --- one case -----------------------------------------------------------------------------------------

def case_of(row: dict[str, Any]) -> Case:
    """The case of one row of the file, as it is when the ticket is drafted."""
    if "source" in row:
        sighting = DataGap(source=row["source"], month=row["month"],
                           last_day=date.fromisoformat(row["last_day"]))
    else:
        sighting = RangeMiss(**{name: row[name] for name in ("series", "month", "forecast", "actual")})
    case = open_case(sighting, trace_id="action-eval", release="local", opened_at=OPENED)
    part = row.get("clear_part")
    facts = [Fact(name=name, value=row[name], unit="units")
             for name in ("change_units", "clear_part_change_units") if name in row]
    left = {"investigate": {"finding": Finding(sentences=[f"{case.title}."], facts=facts,
                                               clear_part=ClearPart(**part) if part else None,
                                               region=case.series.partition("|")[2])},
            "review": {"review": Review(review_id="review-1", verdict=row.get("verdict", "keep"))}}
    path = PATHS[case.kind]
    for step in path[1:path.index("propose") + 1]:
        case = case.changed(status=step, **left.get(case.status, {}))
    return case


def problems_of(row: dict[str, Any], after: Case) -> list[str]:
    """What is wrong with the proposed ticket; [] when the case is right."""
    wanted, action = row["expect"], after.action
    if wanted is None:
        return [] if after.closed_as == "no_action" else ["a ticket was proposed, and none fits"]
    if action is None or {"kind": action.kind, "owner": action.owner} != wanted:
        return [f"the wrong ticket was picked: {action and (action.kind, action.owner)}"]
    found = [f"{REFUSED}: {action.draft_refused}"] if action.draft_refused else []
    text = f"{action.title} {action.body}"
    found += [f"the ticket does not name {words}" for words in _must_name(row)
              if words.lower() not in text.lower()]
    found += _untrue_about_the_part(row, action.body)
    return found + [result.reason for result in check_rules(after, Today(tickets=0)) if not result.passed]


def _untrue_about_the_part(row: dict[str, Any], body: str) -> list[str]:
    """What the text says about the part and the figures of the case do not."""
    part, units = row.get("clear_part"), row.get("clear_part_change_units")
    named = bool(part and units and not row.get("no_name"))
    found = []
    if ("whole change" in body) != (named and part["share_pct"] > 100):
        found.append("the text is wrong about the whole change")
    if part and row.get("no_name") and re.search(rf"\b({part['part']}|{part['split']})\b", body):
        found.append("the text mentions a part without a name")
    if named and not re.search(rf"The {part['part']} [a-z ]+ by {abs(units):,} units", body):
        found.append("the units of the part are not next to it")
    return found


def _must_name(row: dict[str, Any]) -> list[str]:
    series = row.get("source") or row["series"]
    return [month_words(row["month"]), *([] if series == "total" else series.split("|"))]


@dataclass(frozen=True)
class Outcome:
    """How one writer did on every case."""
    score: float
    wrong: dict[str, list[str]]
    actions: list[Any]


def run(writer: Provider) -> Outcome:
    """Every case with ``writer``."""
    rows = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    done = [(row, propose(case_of(row), writer)) for row in rows]
    wrong = {row["id"]: found for row, after in done if (found := problems_of(row, after))}
    return Outcome(score=1 - len(wrong) / len(rows), wrong=wrong,
                   actions=[after.action for _, after in done if after.action])


# --- the command line -----------------------------------------------------------------------------------

def _code_wrote_all(outcome: Outcome) -> bool:
    """Every ticket has code's text and says that the draft was refused; nothing else is wrong with it."""
    only_refused = all(len(found) == 1 and found[0].startswith(REFUSED) for found in outcome.wrong.values())
    return only_refused and all(action.draft_refused and INVENTED not in action.title + action.body
                                for action in outcome.actions)


def fake_checks() -> dict[str, bool]:
    """What the scripted writers must show, by name."""
    expected: dict[str, tuple[GoodWriter, Callable[[Outcome], bool]]] = {
        "a good writer: every case right": (GoodWriter(), lambda outcome: outcome.score == 1.0),
        "a careless writer: every draft repaired": (CarelessWriter(), lambda outcome: outcome.score == 1.0),
        "an inventing writer: code's text on every ticket": (InventingWriter(), _code_wrote_all),
        "a copying writer: code's text on every ticket": (CopyingWriter(), _code_wrote_all),
        "a silent writer: code's text on every ticket": (SilentWriter(), _code_wrote_all)}
    return {name: passes(run(writer)) for name, (writer, passes) in expected.items()}


def real_run(provider: str, model: str | None) -> int:
    """Score one real model against the pass mark."""
    outcome, mark = run(get_provider(provider, model)), load_manifest(FOLDER).eval.pass_mark
    for case, found in outcome.wrong.items():
        print(f"  {case}: {'; '.join(found)}")
    print(f"action agent: score {outcome.score:.3f}, pass mark {mark}")
    return 0 if outcome.score >= mark else 1


def main(argv: list[str] | None = None) -> int:
    """Run the cases; exit code 0 when they pass."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fake", action="store_true", help="scripted writers, offline, $0")
    parser.add_argument("--provider", default="bedrock-converse")
    parser.add_argument("--model")
    arguments = parser.parse_args(argv)
    if not arguments.fake:
        return real_run(arguments.provider, arguments.model)
    checks = fake_checks()
    for name, passed in checks.items():
        print(f"  {'pass' if passed else 'FAIL'}  {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
