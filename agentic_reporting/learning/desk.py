"""The owner's desk: which words lie there, and what the loop remembers of a decision it gave away.

``owner/<word>.<country>.yaml`` is the file for a person (``papers.py``). ``judged/<word>.<country>.json``
is the loop's own memory: the word went to the owner when so many people had explained it. It outlives
the owner's file, so deleting that file is not new evidence, and the same word is not drafted and paid
for month after month. New evidence is as many more different people as a new word needs, or people who
now mean another thing by it.

The words that wait for a yes are not here: the library keeps them (``library.py``), because a yes decides
what may be live.
"""

from __future__ import annotations

import json

from agentic_reporting.blobs import BlobStore
from agentic_reporting.learning import papers
from agentic_reporting.learning.grouping import Item
from agentic_reporting.learning.library import Library
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import Settings
from agentic_reporting.learning.rollout import Move
from agentic_reporting.learning.routing import Decision
from agentic_reporting.learning.targets import Vocabulary

JSON = "application/json"


def _judged(word: str, country: str | None) -> str:
    return f"judged/{papers.paper_id(word, country)}.json"


def decided_before(blobs: BlobStore, item: Item, settings: Settings, run: str) -> Decision | None:
    """The decision that stands from an earlier run; None: look at the word now."""
    if blobs.exists(papers.owner_file(item.word, item.country)):
        return Decision(route="owner", target=item.target, why="its change file is with the owner")
    raw = blobs.get(_judged(item.word, item.country))
    before = json.loads(raw) if raw else None
    if before is None or before["run"] == run or before["target"] != item.target:
        return None
    needed = before["people"] + settings.min_people
    if item.agreeing >= needed:
        return None
    return Decision(route="wait", target=item.target,
                    why=f"it went to the owner before ({before['why']}); {item.agreeing} of the {needed} "
                        "people needed for a new look")


def with_a_person(library: Library, item: Item) -> Decision | None:
    """What a person's answer, or their silence, decides about this word with this meaning; None: nobody was
    asked. So a word is drafted once, and a model that changes its mind cannot undo a yes."""
    place = (item.word, item.country, False)
    yes = next((yes for yes in library.yeses().found
                if (yes.place, yes.target) == (place, item.target)), None)
    if yes is not None:
        return Decision(route="safe", target=item.target, why=f"{yes.by} said yes on {yes.day}: {yes.why}")
    waiting = next((word for word in library.waiting()
                    if (word.place, word.target) == (place, item.target)), None)
    if waiting is None:
        return None
    return Decision(route="wait", target=item.target,
                    why=f"it waits for a person's yes since {waiting.since}: {waiting.id}")


def hand_over(blobs: BlobStore, item: Item, decision: Decision, vocabulary: Vocabulary, run: str) -> None:
    """Put a word on the owner's desk. While its file lies there, the file and the memory stay as they
    are: the first reason, and the number of people who had explained it then."""
    file = papers.owner_file(item.word, item.country)
    if blobs.exists(file):
        return
    _remember(blobs, item.word, item.country,
              {"target": item.target, "people": item.agreeing, "why": decision.why, "run": run})
    text = papers.owner_paper(item, decision, vocabulary, run)
    blobs.put_new(file, text.encode("utf-8"), papers.YAML)


def report_taken_back(blobs: BlobStore, move: Move, vocabulary: Vocabulary, run: str) -> None:
    """Tell the owner about a live word that its own users objected to."""
    name: LearnedName | None = move.before
    if name is None:
        return
    text = papers.taken_back_paper(name, move.why, move.meant_instead, vocabulary, run)
    blobs.put_new(papers.owner_file(name.word, name.country), text.encode("utf-8"), papers.YAML)


def _remember(blobs: BlobStore, word: str, country: str | None, body: dict[str, object]) -> None:
    data = json.dumps(body, indent=1, sort_keys=True, ensure_ascii=False).encode("utf-8")
    blobs.put(_judged(word, country), data, JSON)
