"""The test step: what may go on, after every test question was read the same way.

A name with a person's yes goes on to the release. A name without one is tested too, so that nobody is asked
about a word that would fail; then it waits for a person (``asking.py``).

The free half reads test questions with code only (``regression.py``). The paid half asks the chat's own
model (``paid.py``).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agentic_reporting.learning import asking, grouping, paid, regression, rollout, routing
from agentic_reporting.learning.approvals import Waiting, Yeses, entry_id
from agentic_reporting.learning.grouping import Item
from agentic_reporting.learning.job import (
    Job,
    cap_of,
    dump,
    may_spend,
    names_in,
    need,
    read,
    spend,
    write,
)
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.proposer import Draft
from agentic_reporting.learning.reading import PersonalNames


def _new_names(job: Job, run: str) -> list[LearnedName]:
    """A first trial for each safe word."""
    settings, day = job.policy.settings, need(job, run, "group")["day"]
    names = []
    for row in need(job, run, "route"):
        item, decision = Item.model_validate(row["item"]), routing.Decision.model_validate(row["decision"])
        if decision.route == "safe" and decision.target is not None:
            names.append(rollout.first_trial(item, decision.target, settings, day))
    return names


def tested(job: Job, run: str) -> dict[str, Any]:
    grouped = need(job, run, "group")
    live = {name.place: name for name in job.library.version(grouped["based_on"]).names}
    gone = [LearnedName.model_validate(m["before"]) for m in grouped["moves"] if m["after"] is None]
    base = {place: name for place, name in live.items() if place not in {name.place for name in gone}}
    yeses = job.library.yeses()
    new = [yeses.as_approved(name) for name in _new_names(job, run)]
    moved = names_in(m["after"] for m in grouped["moves"] if m["after"])
    wanted = [yeses.as_approved(name) for name in moved] + new
    approved, asked = _by_yes(wanted, yeses, job.library.waiting())
    kept, refused = _read_the_same(job, base, approved)
    waiting, refused_too = _read_the_same(job, _with(base, kept), asked)
    refused |= refused_too
    results = _paid_results(job, run, _with(base, kept + waiting),
                            [name for name in kept + waiting if name in new])
    refused |= {place: result.refusal for place, result in results.items()
                if result.verdict == "different"}
    untested = {place for place, result in results.items() if result.verdict in ("cap", "not answered")}
    kept, waiting = ([name for name in names if name.place not in refused and name.place not in untested]
                     for names in (kept, waiting))
    names = sorted(_with(base, kept).values(), key=lambda name: (name.word, name.country or ""))
    return {"names": dump(names), "gone": dump(gone),
            "waiting": [_paper(job, run, name).model_dump(mode="json") for name in waiting],
            "refused": {grouping.slug(*place): why for place, why in refused.items()},
            "not_tested": sorted(grouping.slug(*place) for place in untested),
            "cost_usd": sum(result.cost_usd for result in results.values()),
            "questions": len(job.questions), "changed": {n.place: n for n in names} != live}


def _by_yes(names: list[LearnedName], yeses: Yeses,
            waiting: list[Waiting]) -> tuple[list[LearnedName], list[LearnedName]]:
    """(the names a person said yes to, those to ask about). One that waits already is asked about once."""
    known = {word.id for word in waiting}
    approved = [name for name in names if yeses.covers(name)]
    return approved, [name for name in names if name not in approved and entry_id(name) not in known]


def _paper(job: Job, run: str, name: LearnedName) -> Waiting:
    """A tested word with everything a person needs to say no."""
    day = need(job, run, "group")["day"]
    if name.stage == "everywhere":
        countries = tuple(live.country for live in job.library.live().names
                          if live.word == name.word and live.country and live.stage == "country")
        evidence = asking.Evidence({name.target: name.people}, countries=countries)
    else:
        item = next(item for item in map(Item.model_validate, need(job, run, "group")["items"])
                    if (item.word, item.country) == name.place)
        draft = read(job, run, f"drafts/{item.id}")
        evidence = asking.Evidence(item.meanings, Draft.model_validate(draft["draft"]) if draft else None,
                                   only_took=item.only_took)
    return asking.waiting_word(name, evidence, job.vocabulary, day)


def _with(base: dict[grouping.Place, LearnedName], more: Iterable[LearnedName]) -> dict[Any, LearnedName]:
    return {**base, **{name.place: name for name in more}}


def _read_the_same(job: Job, base: dict[grouping.Place, LearnedName],
                   wanted: list[LearnedName]) -> tuple[list[LearnedName], dict[grouping.Place, str]]:
    """The free test: (the names that change nothing, why each of the others may not be released)."""
    tester = regression.Tester(job.vocabulary, job.policy, job.questions, job.document_questions)
    refused: dict[grouping.Place, str] = {}
    for name in wanted:
        if not tester.reads_as_its_target(name):
            refused[name.place] = "it does not read as its own meaning in a question"
        elif (question := tester.clash_with_documents(name)) is not None:
            refused[name.place] = f"it turns a document question into a sales question: {question}"
    kept = [name for name in wanted if name.place not in refused]
    while blamed := tester.changed(base.values(), _with(base, kept).values()):
        refused |= {place: f"it changes how this test question is read: {q}" for place, q in blamed.items()}
        left = [name for name in kept if name.place not in refused]
        if len(left) == len(kept):                    # nobody to blame: release nothing at all
            refused |= {name.place: "the test questions read differently with it" for name in kept}
            left = []
        kept = left
    return kept, refused


def _paid_results(job: Job, run: str, names: dict[grouping.Place, LearnedName],
                  new: list[LearnedName]) -> dict[grouping.Place, paid.PaidResult]:
    """Each new word on the real model. Each result is saved before the next word is paid."""
    if job.asker is None or not new:
        return {}
    settings, cap, earlier = job.policy.settings, cap_of(job), _spent_before(job, run)
    reader = PersonalNames(regression.as_version(names.values()), job.policy)
    tester = paid.PaidTest(reader, job.vocabulary, job.asker,
                           may_spend=lambda spent: may_spend(job, earlier + spent, cap))
    count, results = max(1, settings.paid_questions // len(new)), {}
    for name in new:
        file = f"paid/{grouping.slug(*name.place)}"
        kept = read(job, run, file)
        if kept is None:
            result = tester.word(name, count)
            spend(job, result.cost_usd)
            kept = result.model_dump(mode="json")
            if result.verdict != "cap":
                write(job, run, file, kept)
        else:
            earlier += kept["cost_usd"]
        results[name.place] = paid.PaidResult.model_validate(kept)
    return results


def _spent_before(job: Job, run: str) -> float:
    """What this run paid in its earlier steps: one run, one cap."""
    grouped = need(job, run, "group")
    drafts = [read(job, run, f"drafts/{item['id']}") for item in grouped["items"]]
    return float(sum(draft["cost_usd"] for draft in drafts if draft))
