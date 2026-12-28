"""The monthly run as five steps. Each one reads files, writes one file and returns a small state.

    group -> propose -> route -> test -> release

(The first part of the loop, collecting, happens while people ask: ``learner.py``.)

The same functions run in the cloud (one Lambda call for each step, ``handler.py``) and on a laptop
(``run`` calls them one after another). Rules every step keeps:

* **It can be repeated.** A step whose file is there returns it and does no work and no paid call. A
  draft is saved word by word, so a step that dies after 7 of 10 drafts pays for 3 more, not for 10.
* **It loses nothing.** The records people made are only read. A run that fails is followed by one that
  reads them all again.
* **It releases once.** ``library.release`` knows its own run, whoever repeats it.
* **It stops at its cap.** One cap for all steps of a run (``settings.max_usd``), a share of the day's
  dollars at most, and the one dollar cap for the day. A word that was not reached waits.
* **One word never decides about another.** Each is drafted, judged, tested and paid for alone.
* **A person says yes to every word.** A new word that passed the tests waits (``library.ask``). A word with
  a yes is tested again and starts its trial. No step can say yes, or release a word without one.

Files under ``runs/<run>/``: ``group.json``, ``drafts/<item>.json``, ``route.json``, ``paid/<item>.json``,
``test.json``, ``report.json``; the bucket deletes them after 90 days. For the owner:
``owner/<word>.yaml`` (``desk.py``) and ``git/learned_names.yaml``, a copy of the live version.

**What these files know about people: nothing.** They hold counts, never a person's code. A word is in a
file, and is sent to a model, only when enough different accounts explained it (``settings.min_people``),
counting its spellings with the same letters together. The word itself is still what people typed.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.learning import desk, grouping, papers, proposer, rollout, routing
from agentic_reporting.learning.approvals import Waiting
from agentic_reporting.learning.grouping import Item
from agentic_reporting.learning.job import (
    Job,
    Rejected,
    cap_of,
    may_spend,
    names_in,
    need,
    read,
    spend,
    write,
)
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.signals import day_of
from agentic_reporting.learning.testing import tested

STEPS = ("group", "propose", "route", "test", "release")


# --- 1. group -------------------------------------------------------------------------------------

def group(job: Job, run: str) -> dict[str, Any]:
    """New words as items with their people counted, and what the released names' own people did."""
    done = read(job, run, "group")
    if done is None:
        done = write(job, run, "group", _grouped(job, run))
    return {"run": run, "items": len(done["items"]), "waiting": done["waiting"], "moves": len(done["moves"])}


def _grouped(job: Job, run: str) -> dict[str, Any]:
    settings, live, blocks = job.policy.settings, job.library.live(), job.library.blocks()
    day = day_of(job.clock())
    uses = grouping.uses_of(job.signals.read_all())
    taken = {name.place for name in live.names}
    new = [use for place, use in uses.items() if place not in taken and not blocks.stops(*place)
           and len(use.meant) >= settings.min_people_a_spelling]
    items = grouping.group(new, settings,
                           plain=lambda word: routing.is_plain(word, job.vocabulary, job.policy))
    chosen = _chosen(job, run, items)
    moves = rollout.moves(live.names, uses, settings, blocks)
    moves += rollout.everywhere(live.names, uses, settings, blocks, day)
    return {"day": day, "based_on": live.version, "waiting": len(items) - len(chosen),
            "items": [item.model_dump(mode="json") for item in chosen],
            "moves": [_move_row(move) for move in moves]}


def _chosen(job: Job, run: str, items: list[Item]) -> list[Item]:
    """The items this run looks at. A word with too few people is only counted: it is written to no file.
    ``max_words`` limits the drafts, so a word that needs none takes no place from another, and a word
    with a person's yes always has a place."""
    settings = job.policy.settings
    drafted, approved, others = [], [], []
    for item in items:
        if item.people < settings.min_people:
            continue
        decision = _decided_by_code(job, run, item)
        kind = drafted if decision is None else approved if decision.route == "safe" else others
        kind.append(item)
    return drafted[:settings.max_words] + approved + others[:settings.max_words]


def _move_row(move: rollout.Move) -> dict[str, Any]:
    return {"before": move.before and move.before.model_dump(mode="json"),
            "after": move.after and move.after.model_dump(mode="json"), "why": move.why,
            "meant_instead": move.meant_instead}


# --- 2. propose -----------------------------------------------------------------------------------

def propose(job: Job, run: str) -> dict[str, Any]:
    """One draft for each item that code cannot decide alone. Each is saved before the next is paid."""
    grouped, cap = need(job, run, "group"), cap_of(job)
    spent, drafted = 0.0, 0
    for item in map(Item.model_validate, grouped["items"]):
        if _decided_by_code(job, run, item) is not None:
            continue
        kept = read(job, run, f"drafts/{item.id}")
        if kept is None:
            if not may_spend(job, spent, cap):
                break
            result = proposer.draft(item, job.vocabulary, job.drafter)
            spend(job, result.cost_usd)
            kept = write(job, run, f"drafts/{item.id}", {
                "draft": result.draft and result.draft.model_dump(mode="json"),
                "model": result.model, "cost_usd": result.cost_usd})
        spent += kept["cost_usd"]
        drafted += 1
    return {"run": run, "drafts": drafted, "cost_usd": round(spent, 6)}


def _decided_by_code(job: Job, run: str, item: Item) -> routing.Decision | None:
    """What needs no model: an earlier decision that still stands, then the rules, then a person's answer.
    The rules come first: a word that people no longer agree about gets no trial, whoever said yes."""
    return (desk.decided_before(job.blobs, item, job.policy.settings, run)
            or routing.judge_item(item, job.vocabulary, job.policy)
            or desk.with_a_person(job.library, item))


# --- 3. route -------------------------------------------------------------------------------------

def route(job: Job, run: str) -> dict[str, Any]:
    """Safe, the owner's, never, or not yet: decided by code, with the reason written down."""
    done = read(job, run, "route")
    if done is None:
        items = [Item.model_validate(row) for row in need(job, run, "group")["items"]]
        judged = [(item, _judge(job, run, item)) for item in items]
        done = write(job, run, "route", [{"item": item.model_dump(mode="json"),
                                           "decision": decision.model_dump(mode="json")}
                                          for item, decision in judged])
    for row in done:
        item, decision = Item.model_validate(row["item"]), routing.Decision.model_validate(row["decision"])
        if decision.route == "owner":
            desk.hand_over(job.blobs, item, decision, job.vocabulary, run)
    counts = {name: sum(row["decision"]["route"] == name for row in done)
              for name in ("safe", "owner", "never", "wait")}
    return {"run": run, **counts}


def _judge(job: Job, run: str, item: Item) -> routing.Decision:
    decided = _decided_by_code(job, run, item)
    if decided is not None:
        return decided
    kept = read(job, run, f"drafts/{item.id}")
    if kept is None:
        return routing.Decision(route="wait", why="the run reached its spending cap before this word")
    draft = proposer.Draft.model_validate(kept["draft"]) if kept["draft"] else None
    return routing.judge_draft(item, draft, job.vocabulary, job.policy)


# --- 4. test --------------------------------------------------------------------------------------

def test(job: Job, run: str) -> dict[str, Any]:
    """The names this run would release, after every test question was read the same way. A word that a
    test refuses goes to the owner with the question that refused it."""
    done = read(job, run, "test")
    if done is None:
        done = write(job, run, "test", tested(job, run))
    for row in need(job, run, "route"):
        item = Item.model_validate(row["item"])
        if item.id in done["refused"]:
            doubt = routing.Decision(route="owner", target=item.target, why=done["refused"][item.id])
            desk.hand_over(job.blobs, item, doubt, job.vocabulary, run)
    return {"run": run, "names": len(done["names"]), "refused": len(done["refused"]),
            "changed": done["changed"], "cost_usd": done["cost_usd"]}


test.__test__ = False                  # a step of the run, not a pytest test


# --- 5. release -----------------------------------------------------------------------------------

def release(job: Job, run: str) -> dict[str, Any]:
    """The tested names with a yes as a new version, live by one move of the pointer; the tested words
    without one before a person; a copy for Git; a report."""
    done = read(job, run, "report")
    if done is None:
        done = write(job, run, "report", _released(job, run))
    return {"run": run, "version": done["version"], "released": done["released"]}


def _released(job: Job, run: str) -> dict[str, Any]:
    found, grouped = need(job, run, "test"), need(job, run, "group")
    names, gone = names_in(found["names"]), names_in(found["gone"])
    number = grouped["based_on"]
    waiting = [Waiting.model_validate(row) for row in found["waiting"]]
    job.library.ask(waiting)
    if found["changed"]:
        if gone:
            job.library.hold(gone, day=grouped["day"], why="its own users mean something else by it")
        names = list(job.library.allowed(names))      # a no may have been said while the run was going on
        for row in grouped["moves"]:
            if row["after"] is None:
                desk.report_taken_back(job.blobs, _move(row), job.vocabulary, run)
        new = NamesVersion(version=0, run=run, day=grouped["day"], based_on=grouped["based_on"],
                           why=papers.summary(names, grouped["moves"], gone), names=tuple(names))
        number = job.library.release(new)
        text = papers.git_copy(job.library.version(number), job.vocabulary)
        job.blobs.put(papers.GIT_COPY, text.encode("utf-8"), papers.YAML)
    return {"run": run, "day": grouped["day"], "version": number, "released": bool(found["changed"]),
            "waiting": grouped["waiting"], "refused": found["refused"], "not_tested": found["not_tested"],
            "taken_back": [name.word for name in gone], "asked_a_person": [word.id for word in waiting],
            "decisions": {row["item"]["id"]: row["decision"] for row in need(job, run, "route")},
            "moves": [move["why"] for move in grouped["moves"]]}


def _move(row: dict[str, Any]) -> rollout.Move:
    before, after = (name and LearnedName.model_validate(name) for name in (row["before"], row["after"]))
    return rollout.Move(before, after, row["why"], row["meant_instead"])


# --- all of them ----------------------------------------------------------------------------------

def run_step(job: Job, step: str, run: str) -> dict[str, Any]:
    if step not in STEPS:
        raise Rejected(f"unknown step {step!r}; one of {', '.join(STEPS)}")
    steps = {"group": group, "propose": propose, "route": route, "test": test, "release": release}
    return steps[step](job, run)


def run_all(job: Job, run: str) -> dict[str, Any]:
    """The five steps one after another: a laptop, the tests and the proof."""
    state: dict[str, Any] = {}
    for step in STEPS:
        state = run_step(job, step, run)
    return state
