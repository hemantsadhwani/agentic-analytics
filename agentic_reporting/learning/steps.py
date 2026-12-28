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

Files under ``runs/<run>/``: ``group.json``, ``drafts/<item>.json``, ``route.json``, ``paid/<item>.json``,
``test.json``, ``report.json``; the bucket deletes them after 90 days. For the owner:
``owner/<word>.yaml`` (``desk.py``) and ``git/learned_names.yaml``, a copy of the live version.

**What these files know about people: nothing.** They hold counts, never a person's code. A word is in a
file, and is sent to a model, only when enough different accounts explained it (``settings.min_people``),
counting its spellings with the same letters together. The word itself is still what people typed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning import desk, grouping, paid, papers, proposer, regression, rollout, routing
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
    drafter: Any                       # the model that drafts a change
    asker: Any = None                  # the chat's own model, for the paid test; None: skip it
    questions: tuple[str, ...] = ()    # the free test questions
    document_questions: tuple[str, ...] = ()       # those of them that are about a document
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


def _cap(job: Job) -> float:
    """What this run may spend in all: its own limit, and only a share of what everybody together may
    spend today, so a run never leaves the people without answers."""
    settings = job.policy.settings
    if job.budget is None:
        return settings.max_usd
    return min(settings.max_usd, settings.max_share_of_day * job.budget.status()["usd_cap"])


def _may_spend(job: Job, spent: float, cap: float) -> bool:
    return spent < cap and (job.budget is None or job.budget.under_cap())


def _dump(names: Iterable[LearnedName]) -> list[dict[str, Any]]:
    return [name.model_dump(mode="json") for name in names]


def _names(rows: Iterable[dict[str, Any]]) -> list[LearnedName]:
    return [LearnedName.model_validate(row) for row in rows]


# --- 1. group -------------------------------------------------------------------------------------

def group(job: Job, run: str) -> dict[str, Any]:
    """New words as items with their people counted, and what the released names' own people did."""
    done = _read(job, run, "group")
    if done is None:
        done = _write(job, run, "group", _grouped(job, run))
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
    ``max_words`` limits the drafts, so a word that code decides alone takes no place from another."""
    settings = job.policy.settings
    enough = [item for item in items if item.people >= settings.min_people]
    free = [item for item in enough if _decided_by_code(job, run, item) is not None]
    drafted = [item for item in enough if item not in free]
    return drafted[:settings.max_words] + free[:settings.max_words]


def _move_row(move: rollout.Move) -> dict[str, Any]:
    return {"before": move.before and move.before.model_dump(mode="json"),
            "after": move.after and move.after.model_dump(mode="json"), "why": move.why,
            "meant_instead": move.meant_instead}


# --- 2. propose -----------------------------------------------------------------------------------

def propose(job: Job, run: str) -> dict[str, Any]:
    """One draft for each item that code cannot decide alone. Each is saved before the next is paid."""
    grouped, cap = _need(job, run, "group"), _cap(job)
    spent, drafted = 0.0, 0
    for item in map(Item.model_validate, grouped["items"]):
        if _decided_by_code(job, run, item) is not None:
            continue
        kept = _read(job, run, f"drafts/{item.id}")
        if kept is None:
            if not _may_spend(job, spent, cap):
                break
            result = proposer.draft(item, job.vocabulary, job.drafter)
            _spend(job, result.cost_usd)
            kept = _write(job, run, f"drafts/{item.id}", {
                "draft": result.draft and result.draft.model_dump(mode="json"),
                "model": result.model, "cost_usd": result.cost_usd})
        spent += kept["cost_usd"]
        drafted += 1
    return {"run": run, "drafts": drafted, "cost_usd": round(spent, 6)}


def _decided_by_code(job: Job, run: str, item: Item) -> routing.Decision | None:
    """What needs no model: an earlier decision that still stands, then the rules."""
    return (desk.decided_before(job.blobs, item, job.policy.settings, run)
            or routing.judge_item(item, job.vocabulary, job.policy))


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
        if decision.route == "owner":
            desk.hand_over(job.blobs, item, decision, job.vocabulary, run)
    counts = {name: sum(row["decision"]["route"] == name for row in done)
              for name in ("safe", "owner", "never", "wait")}
    return {"run": run, **counts}


def _judge(job: Job, run: str, item: Item) -> routing.Decision:
    decided = _decided_by_code(job, run, item)
    if decided is not None:
        return decided
    kept = _read(job, run, f"drafts/{item.id}")
    if kept is None:
        return routing.Decision(route="wait", why="the run reached its spending cap before this word")
    draft = proposer.Draft.model_validate(kept["draft"]) if kept["draft"] else None
    return routing.judge_draft(item, draft, job.vocabulary, job.policy)


# --- 4. test --------------------------------------------------------------------------------------

def test(job: Job, run: str) -> dict[str, Any]:
    """The names this run would release, after every test question was read the same way. A word that a
    test refuses goes to the owner with the question that refused it."""
    done = _read(job, run, "test")
    if done is None:
        done = _write(job, run, "test", _tested(job, run))
    for row in _need(job, run, "route"):
        item = Item.model_validate(row["item"])
        if item.id in done["refused"]:
            doubt = routing.Decision(route="owner", target=item.target, why=done["refused"][item.id])
            desk.hand_over(job.blobs, item, doubt, job.vocabulary, run)
    return {"run": run, "names": len(done["names"]), "refused": len(done["refused"]),
            "changed": done["changed"], "cost_usd": done["cost_usd"]}


test.__test__ = False                  # a step of the run, not a pytest test


def _new_names(job: Job, run: str) -> list[LearnedName]:
    """A first trial for each safe word."""
    settings, day = job.policy.settings, _need(job, run, "group")["day"]
    names = []
    for row in _need(job, run, "route"):
        item, decision = Item.model_validate(row["item"]), routing.Decision.model_validate(row["decision"])
        if decision.route == "safe" and decision.target is not None:
            names.append(rollout.first_trial(item, decision.target, settings, day))
    return names


def _tested(job: Job, run: str) -> dict[str, Any]:
    grouped = _need(job, run, "group")
    live = {name.place: name for name in job.library.version(grouped["based_on"]).names}
    gone = [LearnedName.model_validate(m["before"]) for m in grouped["moves"] if m["after"] is None]
    base = {place: name for place, name in live.items() if place not in {name.place for name in gone}}
    new = _new_names(job, run)
    wanted = _names(m["after"] for m in grouped["moves"] if m["after"]) + new
    kept, refused = _read_the_same(job, base, wanted)
    results = _paid_results(job, run, _with(base, kept), [name for name in kept if name in new])
    refused |= {place: result.refusal for place, result in results.items()
                if result.verdict == "different"}
    untested = {place for place, result in results.items() if result.verdict in ("cap", "not answered")}
    kept = [name for name in kept if name.place not in refused and name.place not in untested]
    names = sorted(_with(base, kept).values(), key=lambda name: (name.word, name.country or ""))
    return {"names": _dump(names), "gone": _dump(gone),
            "refused": {grouping.slug(*place): why for place, why in refused.items()},
            "not_tested": sorted(grouping.slug(*place) for place in untested),
            "cost_usd": sum(result.cost_usd for result in results.values()),
            "questions": len(job.questions), "changed": {n.place: n for n in names} != live}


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
    settings, cap, earlier = job.policy.settings, _cap(job), _spent_before(job, run)
    reader = PersonalNames(regression.as_version(names.values()), job.policy)
    tester = paid.PaidTest(reader, job.vocabulary, job.asker,
                           may_spend=lambda spent: _may_spend(job, earlier + spent, cap))
    count, results = max(1, settings.paid_questions // len(new)), {}
    for name in new:
        file = f"paid/{grouping.slug(*name.place)}"
        kept = _read(job, run, file)
        if kept is None:
            result = tester.word(name, count)
            _spend(job, result.cost_usd)
            kept = result.model_dump(mode="json")
            if result.verdict != "cap":
                _write(job, run, file, kept)
        else:
            earlier += kept["cost_usd"]
        results[name.place] = paid.PaidResult.model_validate(kept)
    return results


def _spent_before(job: Job, run: str) -> float:
    """What this run paid in its earlier steps: one run, one cap."""
    grouped = _need(job, run, "group")
    drafts = [_read(job, run, f"drafts/{item['id']}") for item in grouped["items"]]
    return float(sum(draft["cost_usd"] for draft in drafts if draft))


# --- 5. release -----------------------------------------------------------------------------------

def release(job: Job, run: str) -> dict[str, Any]:
    """The tested names as a new version, live by one move of the pointer; a copy for Git; a report."""
    done = _read(job, run, "report")
    if done is None:
        done = _write(job, run, "report", _released(job, run))
    return {"run": run, "version": done["version"], "released": done["released"]}


def _released(job: Job, run: str) -> dict[str, Any]:
    tested, grouped = _need(job, run, "test"), _need(job, run, "group")
    names, gone = _names(tested["names"]), _names(tested["gone"])
    number = grouped["based_on"]
    if tested["changed"]:
        if gone:
            job.library.hold(gone, day=grouped["day"], why="its own users mean something else by it")
        blocks = job.library.blocks()                 # a no may have been said while the run was going on
        names = [name for name in names if not blocks.removes(name)]
        for row in grouped["moves"]:
            if row["after"] is None:
                desk.report_taken_back(job.blobs, _move(row), job.vocabulary, run)
        new = NamesVersion(version=0, run=run, day=grouped["day"], based_on=grouped["based_on"],
                           why=papers.summary(names, grouped["moves"], gone), names=tuple(names))
        number = job.library.release(new)
        text = papers.git_copy(job.library.version(number), job.vocabulary)
        job.blobs.put(papers.GIT_COPY, text.encode("utf-8"), papers.YAML)
    return {"run": run, "day": grouped["day"], "version": number, "released": bool(tested["changed"]),
            "waiting": grouped["waiting"], "refused": tested["refused"], "not_tested": tested["not_tested"],
            "taken_back": [name.word for name in gone],
            "decisions": {row["item"]["id"]: row["decision"] for row in _need(job, run, "route")},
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
