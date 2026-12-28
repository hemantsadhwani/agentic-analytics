"""Safe, or a person's decision? Code only: the model that drafts a change never judges it.

======== ==================================================================================
wait     too few different people so far. Nothing happens; the word is counted again next time
never    a word about access or safety. Dropped: not drafted, not released, not sent to anybody
owner    a business decision, or a doubt. A change file is written for the owner's pull request
safe     a new name for a thing that exists, where the word had no meaning before. It is tested, and then
         a person must say yes to it (``approvals.py``)
======== ==================================================================================

One spelling is judged at a time, so a doubt about "umsatz net" says nothing about "umsatz".

``judge_item`` runs before the model is asked, so a doubtful word costs nothing. ``judge_draft`` runs
after it: the model's draft must point to a thing that exists and to the same thing the people meant.
Two "yes" are needed, one from different people and one from the model. They are not independent: the
model is shown what the people meant. Both can be wrong together, and in the second proof they were
(ADR-0046). So "safe" is not "live": the third yes is a person's.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agentic_reporting import followup, forecast_chat, memory
from agentic_reporting.investigate import gate
from agentic_reporting.learning.grouping import Item
from agentic_reporting.learning.policy import Policy
from agentic_reporting.learning.proposer import Draft
from agentic_reporting.learning.targets import Vocabulary, label, meaning_of, phrase, split_value
from agentic_reporting.learning.words import bare, letters, word_key
from agentic_reporting.schema_graph import STOP

Route = Literal["wait", "never", "owner", "safe"]
# Words that steer a question to a route ("why", "fell", "forecast", "and", "for") have a job already.
# Two of them together may still be a trade word: "sell-in".
_ROUTE_WORDS = frozenset(gate.VOCAB | forecast_chat.VOCAB | followup.FILLER | STOP)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    route: Route
    why: str
    target: str | None = None
    same_thing: bool = True        # False: the word is another measure, a formula or a level, so the
                                   # owner's file must not suggest it as a second name for the target


def meaning_today(word: str, vocabulary: Vocabulary) -> str | None:
    """What the word (its key) means to everybody today, in words, or None when it is new. A term may hold a
    known word when another part of it is new: "D2C orders" is not "orders". Never a word of time."""
    target = meaning_of(word, vocabulary)
    if target is not None:
        return label(target, vocabulary)
    stems = word.split()
    governed = [stem for stem in stems if stem in vocabulary.governed]
    if len(governed) == len(stems) or memory.TIME_WORDS.intersection(governed):
        return f"'{governed[0]}' is a word of the shared vocabulary"
    if (len(stems) == 1 and stems[0] in _ROUTE_WORDS) or gate.is_why(word) or \
            memory.is_forecast_question(word):
        return "it says what kind of question this is"
    if tuple(stems) in vocabulary.name_parts:
        return "it is part of a name in the data"
    return None


_PLURAL_IN_ES = re.compile(r"(?:s|x|z|ch|sh)e$")      # "taxes" has the stem "taxe"


def _listed(word: str, listed: frozenset[str]) -> str | None:
    """The first part of the word (its key) that is on a list of the policy. "sell out" on a list also
    stops "sellout" and "dealer sell-out", and "tax" also stops "taxes"."""
    parts, wanted = word.split(), {bare(entry): entry for entry in sorted(listed)}
    runs = [bare("".join(parts[start:end])) for start in range(len(parts))
            for end in range(start + 1, len(parts) + 1)]
    forms = (form for run in runs for form in (run, run[:-1] if _PLURAL_IN_ES.search(run) else run))
    return next((wanted[form] for form in forms if form in wanted), None)


def is_plain(word: str, vocabulary: Vocabulary, policy: Policy) -> bool:
    """No list and no meaning speaks against the word itself."""
    doubted = policy.never_words | policy.formula_words | policy.other_measures
    return _listed(word, doubted) is None and meaning_today(word, vocabulary) is None


def judge_item(item: Item, vocabulary: Vocabulary, policy: Policy) -> Decision | None:
    """What code can decide without a model; None: the model may draft a change."""
    if (word := _listed(item.word, policy.never_words)) is not None:
        return Decision(route="never", why=f"'{word}' is about access or safety")
    told = item.people
    if told < policy.settings.min_people:
        return Decision(route="wait", why=f"{told} of the {policy.settings.min_people} different people "
                                          "needed have shown what they mean")
    target = item.target
    if target is None or item.agreement < policy.settings.agreement:
        return Decision(route="owner", target=target,
                        why=f"people disagree: {item.agreeing} of {told} mean the same thing")
    if (today := meaning_today(item.word, vocabulary)) is not None:
        return Decision(route="owner", target=target, why=f"'{item.typed}' already has a meaning: {today}")
    if (word := _listed(item.word, policy.formula_words)) is not None:
        return Decision(route="owner", target=target, why=f"'{word}' says how a number is worked out",
                        same_thing=False)
    if (word := _listed(item.word, policy.other_measures)) is not None:
        return Decision(route="owner", target=target, why=f"'{word}' is another business measure",
                        same_thing=False)
    return _judge_target(item, target, vocabulary, policy)


def _judge_target(item: Item, target: str, vocabulary: Vocabulary, policy: Policy) -> Decision | None:
    """The thing itself: it must exist, and a product or a customer needs more than a likeness."""
    if phrase(target, vocabulary) is None:
        return Decision(route="owner", why="what people meant does not exist, or has no clear name")
    column, value = split_value(target)
    if column in policy.owner_decides_names_of and letters(item.typed) != letters(value):
        return Decision(route="owner", target=target,
                        why=f"'{item.typed}' is only similar to {label(target, vocabulary)}")
    return None


def _judge_english(draft: Draft, target: str | None, vocabulary: Vocabulary, policy: Policy) -> str | None:
    """Why the word's own translation speaks against it, or None. The lists of the policy are English;
    this is how they reach a foreign word: "nettomarge" says "net margin", and "net" is a formula word.
    The model only translates; code reads the translation."""
    said = word_key(draft.in_english)
    if target is not None and said and meaning_of(said, vocabulary) == target:
        return None                        # it is the thing's own name, such as "gross margin percent"
    stopped = policy.formula_words | policy.other_measures | policy.never_words
    listed = _listed(said, stopped)
    if listed is not None:
        return f"in English it says '{draft.in_english}', and '{listed}' is not part of a plain name"
    means = meaning_of(said, vocabulary) if said else None
    if means is not None:
        return f"in English it says '{draft.in_english}', and that is {label(means, vocabulary)}"
    return None


def judge_draft(item: Item, draft: Draft | None, vocabulary: Vocabulary, policy: Policy) -> Decision:
    """The last word, by code: the typed draft against the people, the vocabulary and the policy."""
    target = item.target
    if draft is None:
        return Decision(route="owner", target=target, why="the model gave no usable draft")
    if draft.kind != "new_name":
        return Decision(route="owner", target=target, same_thing=False,
                        why=f"the model reads it as {draft.kind.replace('_', ' ')}: {draft.reason}")
    if (doubt := _judge_english(draft, target, vocabulary, policy)) is not None:
        return Decision(route="owner", target=target, why=doubt, same_thing=False)
    if draft.target != target or target is None or phrase(target, vocabulary) is None:
        return Decision(route="owner", target=target,
                        why="the model and the people do not point to the same known thing")
    return Decision(route="safe", target=target,
                    why=f"a new name for {label(target, vocabulary)}: {item.agreeing} of "
                        f"{item.people} people and the model agree")
