"""The learning loop's side of the running app: which names a person gets, and what their turn teaches.

    learner = learner_from_env(db, open_state)   # None when LEARNING_ENABLED is not "1"
    options = AskOptions(..., learned=learner.names_for(user.user_id))
    learner.watch_turn(user.user_id, turn)       # signed in: words, meanings, uses, corrections
    learner.watch_public(answer)                 # anonymous: only that a word was not understood

An answer is never worth a lesson: when something here fails, one log line says so and the answer
goes out as it is.

Settings (Terraform ``learning.tf``): ``LEARNING_ENABLED``; ``LEARNING_STORE``, where the versions are
(default: a local folder); ``LEARNING_PERSON_KEY`` (or its ``_ID`` in Secrets Manager), the key of the
scrambled person code. Without the key nothing is collected and nobody is in a trial.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentic_reporting import secret_store
from agentic_reporting.blobs import open_blobs
from agentic_reporting.learning import evidence
from agentic_reporting.learning.library import Library, LiveNames
from agentic_reporting.learning.policy import Policy, load_policy
from agentic_reporting.learning.reading import PersonalNames
from agentic_reporting.learning.signals import ANONYMOUS, Event, Signal, Signals, day_of, person_code
from agentic_reporting.learning.targets import Vocabulary, countries_in, vocabulary_of
from agentic_reporting.learning.words import (
    TypedWord,
    find_word,
    reason_not_to_save,
    unknown_phrases,
    word_key,
)

log = logging.getLogger(__name__)
PERSON_KEY = "LEARNING_PERSON_KEY"
DEFAULT_STORE = Path(".agentic_reporting") / "learning"


@dataclass(frozen=True)
class WatchedTurn:
    """One turn of a signed-in person, as the learner reads it."""

    message: str                         # as typed
    asked: str                           # the standalone question the message became
    answer: Any                          # chat.ChatAnswer
    last: dict[str, Any] | None = None   # the thread's previous turn, as stored


@dataclass
class Learner:
    db: Path
    live: LiveNames
    signals: Signals | None
    secret: str = ""
    policy: Policy = field(default_factory=load_policy)
    clock: Callable[[], float] = time.time

    def _code(self, user_id: str | None) -> str | None:
        return person_code(user_id, self.secret) if user_id and self.secret else None

    def names_for(self, user_id: str | None) -> PersonalNames:
        """The learned names this person sees; ``None``: an anonymous visitor."""
        return PersonalNames.of(self.live.current(), self.policy, self._code(user_id))

    # --- what a turn teaches ------------------------------------------------------------------
    def watch_public(self, answer: Any) -> None:
        """An anonymous question can only say "this word is missing". All of them are one person."""
        if self.signals is not None and answer.unknown:
            self._safely(lambda: self._save_unknown(answer, ANONYMOUS))

    def watch_turn(self, user_id: str, turn: WatchedTurn) -> dict[str, Any]:
        """Save what this turn says about words. Returns what the thread must remember for the next
        turn (kept in the person's own turn, like the rest of the conversation)."""
        code = self._code(user_id)
        if code is not None and self.signals is not None:
            self._safely(lambda: self._learn_from(turn, code))
        remember = {}
        if turn.answer.unknown:
            words = unknown_phrases(turn.answer.question, turn.answer.unknown)
            remember["unknown"] = [word.text for word in words]
        if turn.answer.learned:
            remember["learned"] = turn.answer.learned
        return remember

    def forget(self, user_id: str) -> None:
        """"Forget everything": what this person taught goes too (what everybody learned stays)."""
        code = self._code(user_id)
        if code is not None and self.signals is not None:
            signals = self.signals
            self._safely(lambda: signals.forget(code))

    def _safely(self, lesson: Callable[[], Any]) -> None:
        try:
            lesson()
        except Exception as error:  # noqa: BLE001  a lesson is never worth an answer
            log.warning("learning signal not saved: %s", type(error).__name__)

    def _learn_from(self, turn: WatchedTurn, code: str) -> None:
        vocabulary = vocabulary_of(self.db)
        if turn.answer.route == "memory":
            if turn.answer.status == "answered":
                self._save_taught(turn.message, code, vocabulary)
            return
        last = turn.last or {}
        if evidence.is_correction(turn.message) and last.get("learned"):
            self._save_corrections(turn.message, last["learned"], code, vocabulary)
        elif turn.answer.status == "answered" and last.get("unknown"):
            self._save_meaning(turn, last, code, vocabulary)
        if turn.answer.status == "answered":
            for used in turn.answer.learned or []:
                self._save("used", used["typed"], code, used["country"], used["target"])
        if turn.answer.unknown:
            self._save_unknown(turn.answer, code)

    def _save_unknown(self, answer: Any, code: str) -> None:
        countries = self._countries(answer.question, vocabulary_of(self.db))
        for word in unknown_phrases(answer.question, answer.unknown):
            if reason_not_to_save(word, answer.question, self.policy.first_names) is None:
                for country in countries:
                    self._save("unknown", word.text, code, country)

    def _save_meaning(self, turn: WatchedTurn, last: dict[str, Any], code: str,
                      vocabulary: Vocabulary) -> None:
        """The person said the last question again, in words the product knows."""
        asked = last["standalone"]
        meant = evidence.what_was_meant(asked, last["unknown"], turn.asked, vocabulary)
        place = find_word(asked, word_key(last["unknown"][0])) if meant else None
        if meant is None or place is None:
            return
        word = TypedWord(last["unknown"][0], place.start, place.end)
        if reason_not_to_save(word, asked, self.policy.first_names) is None:
            for country in self._countries(asked, vocabulary):
                self._save("meant", word.text, code, country, meant)

    def _save_corrections(self, message: str, learned: list[dict[str, Any]], code: str,
                          vocabulary: Vocabulary) -> None:
        for used in learned:
            meant = evidence.corrected_to(message, used["target"], vocabulary)
            self._save("corrected", used["typed"], code, used["country"], meant)

    def _save_taught(self, message: str, code: str, vocabulary: Vocabulary) -> None:
        """"Remember that sell-out means internet sales", while everybody's sell-out means something
        else, is a correction. A person's other saved words are their own business and stay private."""
        taught = evidence.taught_by_command(message, vocabulary)
        if taught is None:
            return
        word, target = taught
        for name in self.live.current().names:
            if name.word == word and name.target != target and name.seen_by(code):
                self._save("corrected", name.typed, code, name.country, target)

    def _countries(self, question: str, vocabulary: Vocabulary) -> list[str | None]:
        """One record for each country a question names; one without a country when it names none."""
        return [*countries_in(question, vocabulary, self.policy.country_column)] or [None]

    def _save(self, event: Event, typed: str, code: str, country: str | None,
              meaning: str | None = None) -> None:
        assert self.signals is not None
        now = self.clock()
        self.signals.save(Signal(event, typed, code, day_of(now), meaning, country), now)


def enabled() -> bool:
    return os.environ.get("LEARNING_ENABLED", "").strip() == "1"


def library_from_env() -> Library:
    """The versions' home: ``$LEARNING_STORE``, else a folder on this computer."""
    return Library(open_blobs(os.environ.get("LEARNING_STORE") or DEFAULT_STORE.absolute().as_uri()))


def learner_from_env(db: str | Path, open_state: Callable[[], Any]) -> Learner | None:
    """The app's learner, or None when the feature is off. ``open_state`` gives the state store (or
    None: nothing is collected); it is not called when the feature is off."""
    if not enabled():
        return None
    secret = secret_store.read(PERSON_KEY) if secret_store.is_set(PERSON_KEY) else ""
    if not secret:
        log.warning("%s is not set: no words are collected and nobody is in a trial", PERSON_KEY)
    keep = float(os.environ.get("LEARNING_CACHE_SECONDS") or 60)
    store = open_state()
    signals = Signals(store) if store is not None else None
    return Learner(Path(db), LiveNames(library_from_env(), keep), signals, secret)
