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
* **It stops at its cap.** ``settings.max_usd`` for the run, and the one dollar cap for the day.

Files under ``runs/<run>/``: ``group.json``, ``drafts/<item>.json``, ``route.json``, ``test.json``,
``report.json``. A change for an owner is ``owner/<item>.yaml``; a copy of each version for Git is
``git/learned_names.yaml``. None of them holds a person's code, and a word that only one person typed
is in none of them and is sent to no model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning import grouping, papers, proposer, regression, rollout, routing
from agentic_reporting.learning.grouping import Item
from agentic_reporting.learning.library import Library
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.policy import Policy
from agentic_reporting.learning.reading import PersonalNames
from agentic_reporting.learning.signals import Signals, day_of
from agentic_reporting.learning.targets import Vocabulary

STEPS = ("group", "propose", "route", "test", "release")
_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
JSON = "application/json"


class Rejected(ValueError):
    """The call itself is wrong (no run name, a step out of order). Not retried."""


@dataclass
class Job:
    """What a run needs, built once per process (``handler.job_from_env``)."""

    blobs: BlobStore
    signals: Signals
    vocabulary: Vocabulary
    policy: Policy
    embedder: Any                      # words → vectors
    drafter: Any                       # the model that drafts a change
    asker: Any = None                  # the chat's own model, for the paid questions; None: skip them
    questions: tuple[str, ...] = ()    # the free test questions
    budget: Any = None                 # day_budget: the one dollar cap everybody shares
    clock: Callable[[], float] = lambda: 0.0

    @property
    def library(self) -> Library:
        return Library(self.blobs)


# --- small helpers --------------------------------------------------------------------------------

def _path(run: str, name: str) -> str:
    if not _RUN.fullmatch(run or ""):
        raise Rejected(f"bad run name {run!r}")
    return f"runs/{run}/{name}.json"


def _read(job: Job, run: str, name: str) -> Any | None:
    raw = job.blobs.get(_path(run, name))
    return json.loads(raw) if raw else None


def _need(job: Job, run: str, name: str) -> Any:
    found = _read(job, run, name)
    if found is None:
        raise Rejected(f"step '{name}' of run {run} has not finished")
    return found


def _write(job: Job, run: str, name: str, body: Any) -> Any:
    """The first result of a step is its result: a second attempt gets the same one back."""
    data = json.dumps(body, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return body if job.blobs.put_new(_path(run, name), data, JSON) else _need(job, run, name)


def _spend(job: Job, usd: float) -> None:
    if job.budget is not None and usd > 0:
        job.budget.spend(usd)


def _may_spend(job: Job, spent: float) -> bool:
    return spent < job.policy.settings.max_usd and (job.budget is None or job.budget.under_cap())


def _dump(names: Iterable[LearnedName]) -> list[dict[str, Any]]:
    return [name.model_dump(mode="json") for name in names]


def _names(rows: Iterable[dict[str, Any]]) -> list[LearnedName]:
    return [LearnedName.model_validate(row) for row in rows]


# --- 1. group -------------------------------------------------------------------------------------

def group(job: Job, run: str) -> dict[str, Any]:
    """New words as items with their people counted, and what the released names' own people did."""
    done = _read(job, run, "group")
    if done is None:
        done = _write(job, run, "group", _grouped(job))
    return {"run": run, "items": len(done["items"]), "moves": len(done["moves"])}


def _grouped(job: Job) -> dict[str, Any]:
    settings, live = job.policy.settings, job.library.live()
    day = day_of(job.clock())
    uses = grouping.uses_of(job.signals.read_all())
    taken = {name.place for name in live.names} | {(h.word, h.country) for h in job.library.held()}
    new = [use for place, use in uses.items()
           if place not in taken and len(use.asked) >= settings.min_people_a_spelling]
    new.sort(key=lambda use: (-len(use.asked), use.word, use.country or ""))
    items, cost = grouping.group(new[:settings.max_words], job.embedder, settings)
    _spend(job, cost)
    moves = rollout.moves(live.names, uses, settings)
    moves += rollout.everywhere(live.names, uses, settings, day)
    return {"day": day, "based_on": live.version, "cost_usd": cost,
            "items": [item.model_dump(mode="json") for item in items],
            "moves": [{"before": m.before and m.before.model_dump(mode="json"),
                       "after": m.after and m.after.model_dump(mode="json"), "why": m.why} for m in moves]}


# --- 2. propose -----------------------------------------------------------------------------------

def propose(job: Job, run: str) -> dict[str, Any]:
    """One draft for each item that code cannot decide alone. Each is saved before the next is paid."""
    items = [Item.model_validate(row) for row in _need(job, run, "group")["items"]]
    spent = drafted = 0.0
    for item in items:
        if _decided_by_code(job, item) is not None:
            continue
        kept = _read(job, run, f"drafts/{item.id}")
        if kept is None:
            if not _may_spend(job, spent):
                break
            result = proposer.draft(item, job.vocabulary, job.drafter)
            _spend(job, result.cost_usd)
            kept = _write(job, run, f"drafts/{item.id}", {
                "draft": result.draft and result.draft.model_dump(mode="json"),
                "model": result.model, "cost_usd": result.cost_usd})
        spent += kept["cost_usd"]
        drafted += 1
    return {"run": run, "drafts": int(drafted), "cost_usd": round(spent, 6)}


def _decided_by_code(job: Job, item: Item) -> routing.Decision | None:
    if job.blobs.exists(papers.owner_file(item.id)):
        return routing.Decision(route="owner", target=item.target, why="its change file is with the owner")
    return routing.judge_item(item, job.vocabulary, job.policy)


# --- 3. route -------------------------------------------------------------------------------------

def route(job: Job, run: str) -> dict[str, Any]:
    """Safe, the owner's, never, or not yet: decided by code, with the reason written down."""
    done = _read(job, run, "route")
    if done is None:
        items = [Item.model_validate(row) for row in _need(job, run, "group")["items"]]
        judged = [(item, _judge(job, run, item)) for item in items]
        done = _write(job, run, "route", [{"item": item.model_dump(mode="json"),
                                           "decision": decision.model_dump(mode="json")}
                                          for item, decision in judged])
    for row in done:
        item, decision = Item.model_validate(row["item"]), routing.Decision.model_validate(row["decision"])
        if decision.route == "owner":           # put_new: a file the owner is working on stays as it is
            text = papers.owner_paper(item, decision, job.vocabulary, run)
            job.blobs.put_new(papers.owner_file(item.id), text.encode("utf-8"), papers.YAML)
    counts = {name: sum(row["decision"]["route"] == name for row in done)
              for name in ("safe", "owner", "never", "wait")}
    return {"run": run, **counts}


def _judge(job: Job, run: str, item: Item) -> routing.Decision:
    decided = _decided_by_code(job, item)
    if decided is not None:
        return decided
    kept = _read(job, run, f"drafts/{item.id}")
    if kept is None:
        return routing.Decision(route="wait", why="the run reached its spending cap before this word")
    draft = proposer.Draft.model_validate(kept["draft"]) if kept["draft"] else None
    return routing.judge_draft(item, draft, job.vocabulary, job.policy)


# --- 4. test --------------------------------------------------------------------------------------

def test(job: Job, run: str) -> dict[str, Any]:
    """The names this run would release, after every test question was read the same way."""
    done = _read(job, run, "test")
    if done is None:
        done = _write(job, run, "test", _tested(job, run))
    return {"run": run, "names": len(done["names"]), "refused": len(done["refused"]),
            "changed": done["changed"], "cost_usd": done["cost_usd"]}


test.__test__ = False                  # a step of the run, not a pytest test


def _new_names(job: Job, run: str) -> list[LearnedName]:
    """A first trial for each safe word, in each spelling that enough people typed."""
    settings, day = job.policy.settings, _need(job, run, "group")["day"]
    names = []
    for row in _need(job, run, "route"):
        item, decision = Item.model_validate(row["item"]), routing.Decision.model_validate(row["decision"])
        if decision.route != "safe" or decision.target is None:
            continue
        names += rollout.first_trial(item, decision.target, settings, day)
    return names


def _tested(job: Job, run: str) -> dict[str, Any]:
    grouped = _need(job, run, "group")
    live = {name.place: name for name in job.library.version(grouped["based_on"]).names}
    gone = [LearnedName.model_validate(m["before"]) for m in grouped["moves"] if m["after"] is None]
    base = {place: name for place, name in live.items() if place not in {name.place for name in gone}}
    wanted = _names(m["after"] for m in grouped["moves"] if m["after"]) + _new_names(job, run)
    tester = regression.Tester(job.vocabulary, job.policy, job.questions)
    refused = {name.word: "it does not read as its own meaning in a question" for name in wanted
               if not tester.reads_as_its_target(name)}
    kept = [name for name in wanted if name.word not in refused]
    while blamed := tester.changed(base.values(), _with(base, kept).values()):
        refused |= {word: f"it changes how this test question is read: {q}" for word, q in blamed.items()}
        kept = [name for name in kept if name.word not in refused]
        if not kept:
            break
    cost, clash = _ask_the_real_model(job, base, kept)
    if clash is not None:
        refused |= {name.word: f"with the new words this answer changed: {clash}" for name in kept}
        kept = []
    names = sorted(_with(base, kept).values(), key=lambda name: (name.word, name.country or ""))
    return {"names": _dump(names), "gone": _dump(gone), "refused": refused, "cost_usd": cost,
            "questions": len(job.questions), "changed": {n.place: n for n in names} != live}


def _with(base: dict[grouping.Place, LearnedName], more: Iterable[LearnedName]) -> dict[Any, LearnedName]:
    return {**base, **{name.place: name for name in more}}


def _ask_the_real_model(job: Job, base: dict[grouping.Place, LearnedName],
                        kept: list[LearnedName]) -> tuple[float, str | None]:
    """A few golden questions, with today's names and with the new ones. (cost, the first question
    whose rows changed). Not run when nothing new would be released."""
    if job.asker is None or not kept:
        return 0.0, None
    before = PersonalNames(regression.as_version(base.values()), job.policy)
    after = PersonalNames(regression.as_version(_with(base, kept).values()), job.policy)
    spent = 0.0
    for question in regression.paid_questions(job.policy.settings.paid_questions):
        if not _may_spend(job, spent):
            return spent, "the spending cap was reached before the test was complete"
        was, cost_before = regression.ask_for_rows(question, before, job.vocabulary, job.asker)
        now, cost_after = regression.ask_for_rows(question, after, job.vocabulary, job.asker)
        _spend(job, cost_before + cost_after)
        spent += cost_before + cost_after
        if was != now:
            return spent, question
    return spent, None


# --- 5. release -----------------------------------------------------------------------------------

def release(job: Job, run: str) -> dict[str, Any]:
    """The tested names as a new version, live by one move of the pointer; a copy for Git; a report."""
    tested, grouped = _need(job, run, "test"), _need(job, run, "group")
    names, gone = _names(tested["names"]), _names(tested["gone"])
    number = grouped["based_on"]
    if tested["changed"]:
        if gone:
            job.library.hold(gone, day=grouped["day"], why="its own users corrected it")
        new = NamesVersion(version=0, run=run, day=grouped["day"], based_on=grouped["based_on"],
                           why=papers.summary(names, grouped["moves"], gone), names=tuple(names))
        number = job.library.release(new)
        text = papers.git_copy(job.library.version(number), job.vocabulary)
        job.blobs.put(papers.GIT_COPY, text.encode("utf-8"), papers.YAML)
    report = {"run": run, "day": grouped["day"], "version": number, "released": bool(tested["changed"]),
              "refused": tested["refused"], "taken_back": [name.word for name in gone],
              "decisions": {row["item"]["id"]: row["decision"] for row in _need(job, run, "route")},
              "moves": [move["why"] for move in grouped["moves"]]}
    _write(job, run, "report", report)
    return {"run": run, "version": number, "released": bool(tested["changed"])}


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
