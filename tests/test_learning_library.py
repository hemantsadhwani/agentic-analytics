"""The learned names' versions: released once, one number to go back, nothing lost (ADR-0046)."""

from __future__ import annotations

import pytest
from learning_helpers import approve

from agentic_reporting.blobs import LocalBlobs
from agentic_reporting.learning.library import Library, LiveNames, Superseded
from agentic_reporting.learning.names import LearnedName, NamesVersion


def name(word: str, country: str | None = "France", target: str = "metric:reseller_sales") -> LearnedName:
    return LearnedName(word=word, typed=word, target=target, country=country, stage="country", people=6,
                       since="2027-01-01")


def version(run: str, based_on: int, *names: LearnedName) -> NamesVersion:
    return NamesVersion(version=0, run=run, day="2027-01-01", based_on=based_on, why="a test", names=names)


class DiesAt(LocalBlobs):
    """A store that fails once, at the write with this number: the step dies halfway."""

    def __init__(self, root, write: int) -> None:
        super().__init__(root)
        self.left = write

    def _count(self) -> None:
        self.left -= 1
        if self.left == 0:
            raise ConnectionError("the function was stopped here")

    def put_new(self, *args):
        self._count()
        return super().put_new(*args)

    def replace(self, *args):
        self._count()
        return super().replace(*args)


@pytest.fixture
def library(tmp_path) -> Library:
    """A person has said yes to both words of these tests (without a yes: test_learning_approvals.py)."""
    library = Library(LocalBlobs(tmp_path))
    approve(library, name("takings"), name("lids"))
    return library


def test_nothing_learned_is_version_zero(library):
    assert library.live().version == 0 and library.live().names == ()


def test_a_release_repeated_changes_nothing(library):
    first = library.release(version("run-1", 0, name("takings")))
    again = library.release(version("run-1", 0, name("takings")))
    assert (first, again) == (1, 1)
    assert library.numbers() == [0, 1] and len(library.pointer().moves) == 1


@pytest.mark.parametrize("dies_at", [1, 2])
def test_a_release_that_dies_halfway_is_finished_by_the_retry(library, tmp_path, dies_at):
    library = Library(DiesAt(tmp_path, dies_at))
    with pytest.raises(ConnectionError):
        library.release(version("run-1", 0, name("takings")))
    assert library.live().version == 0                       # half a release shows nobody anything
    assert library.release(version("run-1", 0, name("takings"))) == 1
    assert library.numbers() == [0, 1] and library.live().at("takings", "France") is not None


def test_the_slower_of_two_runs_stops(library):
    library.release(version("run-1", 0, name("takings")))
    with pytest.raises(Superseded):
        library.release(version("run-2", 0, name("lids")))
    assert [n.word for n in library.live().names] == ["takings"]


def test_going_back_is_one_number_and_the_word_does_not_return_by_itself(library):
    library.release(version("run-1", 0, name("takings")))
    library.release(version("run-2", 1, name("takings"), name("lids")))
    library.roll_back(1, by="owner", day="2027-01-02", why="lids was wrong")
    assert [n.word for n in library.live().names] == ["takings"]
    assert [(h.word, h.country) for h in library.held()] == [("lids", "France")]


def test_a_retry_after_a_rollback_does_not_release_again(library):
    library.release(version("run-1", 0, name("takings")))
    library.roll_back(0, by="owner", day="2027-01-02", why="stop")
    assert library.release(version("run-1", 0, name("takings"))) == 1    # done before: only reported
    assert library.live().version == 0


def test_going_forward_again_frees_the_words(library):
    library.release(version("run-1", 0, name("takings")))
    library.roll_back(0, by="owner", day="2027-01-02", why="stop")
    library.roll_back(1, by="owner", day="2027-01-03", why="it was right")
    assert library.live().version == 1 and library.held() == []


def test_one_word_can_be_taken_back_alone(library):
    library.release(version("run-1", 0, name("takings"), name("lids")))
    assert library.take_back("lids", "France", by="owner", day="2027-01-02", why="wrong") == 2
    assert [n.word for n in library.live().names] == ["takings"]
    assert [h.word for h in library.held()] == ["lids"]


def test_the_app_reads_a_new_version_after_the_wait_and_survives_a_broken_store(library):
    now = [0.0]
    live = LiveNames(library, keep_seconds=60, clock=lambda: now[0])
    assert live.current().version == 0
    library.release(version("run-1", 0, name("takings")))
    assert live.current().version == 0                       # still kept
    now[0] = 61
    assert live.current().version == 1
    library.blobs.put("live.json", b"not json", "application/json")
    now[0] = 200
    assert live.current().version == 1


def test_a_trial_shows_the_same_people_the_word_and_never_an_anonymous_visitor():
    trial = name("takings").model_copy(update={"stage": "trial", "percent": 25})
    people = [f"person-{n}" for n in range(400)]
    seen = [p for p in people if trial.seen_by(p)]
    assert 60 < len(seen) < 140 and seen == [p for p in people if trial.seen_by(p)]
    wider = trial.model_copy(update={"percent": 50})
    assert all(wider.seen_by(p) for p in seen)               # nobody loses it when the trial widens
    assert not trial.seen_by("anonymous") and not trial.seen_by(None)
