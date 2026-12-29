"""The learning loop's side of the running app: which names a person gets, and what their turn teaches.

    learner = learner_from_env(db, open_state)   # None when LEARNING_ENABLED is not "1"
    options = AskOptions(..., learned=learner.names_for(user.user_id))
    learner.watch_turn(user.user_id, turn)       # signed in: meanings, uses, corrections

An anonymous visitor gets the learned names that are past their trial, and leaves nothing behind.

An answer is never worth a lesson: when something here fails, one log line says so and the answer
goes out as it is.

Settings (Terraform ``learning.tf``): ``LEARNING_ENABLED`` ("1"; or "paused": it only forgets);
``LEARNING_STORE``, where the versions are (default: a local folder); ``LEARNING_PERSON_KEY_ID``, the secret
in Secrets Manager that holds the key of the scrambled person code (``LEARNING_PERSON_KEY``, the key itself,
is for a laptop and the tests). The key is read when it is first needed. Without it nothing is collected and
nobody is in a trial.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting import corrections, secret_store
from agentic_reporting.blobs import open_blobs
from agentic_reporting.learning import terms
from agentic_reporting.learning.library import Library, LiveNames
from agentic_reporting.learning.policy import Policy, load_policy
from agentic_reporting.learning.reading import PersonalNames
from agentic_reporting.learning.signals import Event, Signal, Signals, day_of, person_code
from agentic_reporting.learning.targets import Vocabulary, countries_in, vocabulary_of
from agentic_reporting.learning.words import CapitalNouns, reason_not_to_save

log = logging.getLogger(__name__)
PERSON_KEY = "LEARNING_PERSON_KEY"
RETRY_SECONDS = 300.0              # after a failed read of the key
DEFAULT_STORE = Path(".agentic_reporting") / "learning"


@dataclass(frozen=True)
class WatchedTurn:
    """One turn of a signed-in person, as the learner reads it."""

    message: str                         # as typed
    asked: str                           # the standalone question the message became
    answer: Any                          # chat.ChatAnswer
    last: dict[str, Any] | None = None   # the thread's previous turn, as stored


class PersonKey:
    """The key of the scrambled person code, read when it is first needed and then kept. A read that
    fails stops nothing: nothing is collected until a later read works."""

    def __init__(self, read: Callable[[], str], clock: Callable[[], float] = time.monotonic) -> None:
        self.read, self.clock = read, clock
        self._value, self._try_after = "", float("-inf")

    def value(self) -> str:
        if not self._value and self.clock() >= self._try_after:
            self._try_after = self.clock() + RETRY_SECONDS
            try:
                self._value = self.read()
            except Exception as error:  # noqa: BLE001  a lesson is never worth an answer
                log.warning("learning: the person key was not read: %s", type(error).__name__)
        return self._value


@dataclass
class Learner:
    db: Path
    live: LiveNames
    signals: Signals | None
    key: PersonKey
    policy: Policy = field(default_factory=load_policy)
    clock: Callable[[], float] = time.time
    paused: bool = False             # it only forgets: no word is saved and no learned name is read

    def _code(self, user_id: str | None) -> str | None:
        secret = self.key.value() if user_id else ""
        return person_code(user_id, secret) if user_id and secret else None

    def names_for(self, user_id: str | None) -> PersonalNames | None:
        """The learned names this person sees; ``user_id`` None: an anonymous visitor. Paused: no names,
        as if the loop were off."""
        if self.paused:
            return None
        return PersonalNames.of(self.live.current(), self.policy, self._code(user_id))

    # --- what a turn teaches ------------------------------------------------------------------
    def watch_turn(self, user_id: str, turn: WatchedTurn) -> dict[str, Any]:
        """Save what this turn says about words. Returns what the thread must remember for the next
        turn (kept in the person's own turn, like the rest of the conversation)."""
        if self.paused:
            return {}
        code = self._code(user_id)
        if code is not None and self.signals is not None:
            try:
                self._learn_from(turn, code)
            except Exception as error:  # noqa: BLE001  a lesson is never worth an answer
                log.warning("learning signal not saved: %s", type(error).__name__)
        remember: dict[str, Any] = {}
        if unknown := terms.not_understood(turn.answer, vocabulary_of(self.db)):
            remember["unknown"] = unknown
        if turn.answer.learned:
            remember["learned"] = turn.answer.learned
        return remember

    def forget(self, user_id: str) -> bool:
        """Delete what this person taught (what everybody learned stays). False: it did not work, and
        the person must be told so."""
        if self.signals is None:
            return True                              # nothing is collected here
        code = self._code(user_id)
        if code is None:
            return False
        try:
            self.signals.forget(code)
        except Exception as error:  # noqa: BLE001  the person is told; the reason is for the log
            log.warning("learning records not deleted: %s", type(error).__name__)
            return False
        return True

    def _learn_from(self, turn: WatchedTurn, code: str) -> None:
        vocabulary = vocabulary_of(self.db)
        if turn.answer.route == "memory":
            if turn.answer.status == "answered":
                self._save_taught(turn.message, code, vocabulary)
            return
        last = turn.last or {}
        learned = last.get("learned")
        if learned:
            self._save_corrections(turn.message, last, code, vocabulary)
        says_no = learned and corrections.is_correction(turn.message)      # that never explains another word
        if turn.answer.status == "answered" and last.get("unknown") and not says_no:
            self._save_meaning(turn, last, code, vocabulary)
        if turn.answer.status == "answered":
            for used in turn.answer.learned or []:
                self._save("used", used["typed"], code, used["country"], used["target"])

    def _save_meaning(self, turn: WatchedTurn, last: dict[str, Any], code: str,
                      vocabulary: Vocabulary) -> None:
        """The person said the last question again, in words the product knows: their own, or ours."""
        asked = last["standalone"]
        found = corrections.explained(asked, last["unknown"], turn.asked, vocabulary)
        if found is None:
            return
        word, meant = found
        took = self._was_offered(turn, last)
        if took and not corrections.may_be_taken(meant, self.policy.suggestions_teach):
            return
        countries = self._countries(asked, vocabulary)
        if reason_not_to_save(word, asked, self.policy.first_names, self._capital_nouns(countries)) is None:
            for country in countries:
                self._save("took" if took else "meant", word.text, code, country, meant)

    def _capital_nouns(self, countries: list[str | None]) -> CapitalNouns | None:
        """The rule for capital letters, when every country of the question writes its nouns with one."""
        rule = self.policy.capital_nouns
        return rule if set(countries) <= rule.countries else None

    @staticmethod
    def _was_offered(turn: WatchedTurn, last: dict[str, Any]) -> bool:
        return any(corrections.was_offered(said, last.get("options")) for said in (turn.message, turn.asked))

    def _save_corrections(self, message: str, last: dict[str, Any], code: str,
                          vocabulary: Vocabulary) -> None:
        for used in last["learned"]:
            meant = None
            if corrections.is_correction(message):
                meant = corrections.corrected_to(message, used["target"], vocabulary)
            if meant is None and corrections.objects(message, used, last["standalone"], vocabulary):
                meant = corrections.NOTHING_KNOWN
            if meant is not None:
                self._save("corrected", used["typed"], code, used["country"], meant)

    def _save_taught(self, message: str, code: str, vocabulary: Vocabulary) -> None:
        """"Remember that umsatz means gross margin", while everybody's umsatz means something else, is a
        correction. A person's other saved words are their own business and stay private."""
        taught = corrections.taught_by_command(message, vocabulary)
        if taught is None or taught[1] is None:
            return
        word, target = taught
        for name in self.live.current().names:
            if name.word == word and name.target != target and name.seen_by(code):
                self._save("corrected", name.typed, code, name.country, target)

    def _countries(self, question: str, vocabulary: Vocabulary) -> list[str | None]:
        """One record for each country a question names; one without a country when it names none."""
        return [*countries_in(question, vocabulary, self.policy.country_column)] or [None]

    def _save(self, event: Event, typed: str, code: str, country: str | None, meaning: str) -> None:
        assert self.signals is not None
        now = self.clock()
        self.signals.save(Signal(event, typed, code, day_of(now), meaning, country), now)


def switch() -> str:
    """"1": on; "paused": it only forgets; anything else: off."""
    return os.environ.get("LEARNING_ENABLED", "").strip()


def library_from_env(for_a_person: bool = False) -> Library:
    """The versions' home: ``$LEARNING_STORE``, else a folder on this computer. ``for_a_person``: the one
    library that may record a yes; only the command line asks for it."""
    store = os.environ.get("LEARNING_STORE") or DEFAULT_STORE.absolute().as_uri()
    return Library(open_blobs(store), for_a_person)


def learner_from_env(db: str | Path, open_state: Callable[[], Any]) -> Learner | None:
    """The app's learner, or None when the feature is off. ``open_state`` gives the state store (or
    None: nothing is collected); it is not called when the feature is off."""
    if switch() not in ("1", "paused"):
        return None
    if not secret_store.is_set(PERSON_KEY):
        log.warning("%s is not set: no words are collected and nobody is in a trial", PERSON_KEY)
    keep = float(os.environ.get("LEARNING_CACHE_SECONDS") or 60)
    store = open_state()
    signals = Signals(store) if store is not None else None
    key = PersonKey(lambda: secret_store.read(PERSON_KEY) if secret_store.is_set(PERSON_KEY) else "")
    return Learner(Path(db), LiveNames(library_from_env(), keep), signals, key,
                   paused=switch() == "paused")
