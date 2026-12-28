"""The files people read: a change prepared for an owner, and the copy of a version for Git.

An owner's file is a prepared change, not a change: a person puts it in a pull request or deletes it.
The loop has no right to open one, and nothing in the product reads these files. While an owner's file
exists the loop leaves that word alone, in every spelling. A no is a command (``refuse``), not a deleted
file: when only the file is deleted, the word is looked at again once more people have explained it
(``desk.py``).

**Both kinds of file hold words that people typed.** Whoever puts one in a public repository publishes
those words. Read them first.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import yaml

from agentic_reporting.learning.grouping import Item, slug
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.routing import Decision
from agentic_reporting.learning.targets import Vocabulary, label, split_value
from agentic_reporting.learning.words import bare

YAML = "application/yaml"
GIT_COPY = "git/learned_names.yaml"


def paper_id(word: str, country: str | None) -> str:
    """One name for all spellings with the same letters: "no-pat" and "nopat" share a file."""
    return slug(bare(word), country)


def owner_file(word: str, country: str | None) -> str:
    return f"owner/{paper_id(word, country)}.yaml"


def as_yaml(comment: str, body: dict[str, Any]) -> str:
    lines = "".join(f"# {line}\n" for line in comment.splitlines())
    return lines + yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=100)


def _suggested_change(item: Item, decision: Decision) -> dict[str, Any]:
    """Where the owner would write it, if they agree."""
    words = [item.typed]
    if not decision.same_thing:
        return {"file": "specs/metrics.yaml", "note": "a definition of its own, or nothing: this is not "
                                                      "a second name for what people picked"}
    column, value = split_value(decision.target or "")
    if column:
        return {"file": "specs/entities.yaml", "column": column, "name": value, "other_names": words}
    if decision.target:
        return {"file": "specs/metrics.yaml", "metric": decision.target.removeprefix("metric:"),
                "add_synonyms": words}
    return {"file": "specs/metrics.yaml", "note": "a definition of its own, or nothing"}


HOW_TO_DECIDE = """A word the learning loop did not decide by itself (ADR-0046). Your decision:
yes: put the change below in a pull request, or write another definition;
no:  python -m agentic_reporting.learning refuse "WORD" --country "COUNTRY" --why "...".
Deleting this file is not a no. It holds a word that people typed: read it before you publish it."""


def owner_paper(item: Item, decision: Decision, vocabulary: Vocabulary, run: str) -> str:
    """The prepared change for one word, with why the loop did not decide it."""
    return as_yaml(HOW_TO_DECIDE, {
        "word": item.typed, "country": item.country or "the questions named no country",
        "why_you": decision.why, "different_people": item.people,
        "what_people_meant": people_by_label(item.meanings, vocabulary),
        "suggested_change": _suggested_change(item, decision), "run": run})


def taken_back_paper(name: LearnedName, why: str, meant_instead: dict[str, int], vocabulary: Vocabulary,
                     run: str) -> str:
    """A live word its own users objected to: gone already, and the owner says what happens next."""
    return as_yaml(HOW_TO_DECIDE, {
        "word": name.typed, "country": name.country or "the questions named no country", "why_you": why,
        "it_meant": label(name.target, vocabulary),
        "what_people_mean_instead": people_by_label(meant_instead, vocabulary),
        "suggested_change": {"note": "nothing, or a definition of its own. To let the loop look at it "
                                     "again: python -m agentic_reporting.learning allow"}, "run": run})


def people_by_label(meanings: dict[str, int], vocabulary: Vocabulary) -> dict[str, int]:
    return {label(target, vocabulary) if target else "something the product does not know": people
            for target, people in meanings.items()}


def git_copy(version: NamesVersion, vocabulary: Vocabulary) -> str:
    """One version as a file for the repository: ``specs/learned_names.yaml`` in a pull request."""
    return as_yaml(
        "A copy of the live learned names (ADR-0046), written by the learning loop. The live version\n"
        "is the one in the store; this copy is for reading and for the history in Git.\n"
        "It holds words that people typed: read it before you put it in a public repository.",
        {"version": version.version, "run": version.run, "day": version.day, "why": version.why,
         "names": [_name_row(name, vocabulary) for name in version.names]})


def _name_row(name: LearnedName, vocabulary: Vocabulary) -> dict[str, Any]:
    seen_by = f"{name.percent}% of signed-in people" if name.stage == "trial" else "everybody"
    return {"word": name.typed, "means": label(name.target, vocabulary), "id": name.target,
            "country": name.country or "every country", "stage": name.stage, "seen_by": seen_by,
            "different_people": name.people, "since": name.since}


def summary(names: Iterable[LearnedName], moves: list[dict[str, Any]], gone: list[LearnedName]) -> str:
    """Why this version exists, in one line for the pointer's history."""
    count = len(list(names))
    return f"{count} learned names after {len(moves)} moves; {len(gone)} taken back"
