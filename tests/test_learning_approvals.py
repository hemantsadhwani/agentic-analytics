"""No learned word reaches anybody before a named person said yes to exactly that word, in that place, with
that meaning (ADR-0046, way A). These tests try every way around it."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from learning_helpers import approve, yes_to

from agentic_reporting.blobs import LocalBlobs
from agentic_reporting.learning import approvals
from agentic_reporting.learning.approvals import Waiting, entry_id
from agentic_reporting.learning.library import LIVE, YESES, Library, NotApproved
from agentic_reporting.learning.names import LearnedName, NamesVersion
from agentic_reporting.learning.words import word_key

ROADS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Road Bikes"
BIKES = "value:DimProductCategory.EnglishProductCategoryName=Bikes"
DAY = "2027-02-01"


def name(typed: str = "etail", country: str | None = "Australia", target: str = ROADS,
         **more) -> LearnedName:
    fields = {"word": word_key(typed), "typed": typed, "target": target, "country": country,
              "stage": "country" if country else "everywhere", "people": 8, "since": DAY} | more
    return LearnedName(**fields)


def version(library: Library, *names: LearnedName, run: str = "a-run") -> NamesVersion:
    return NamesVersion(version=0, run=run, day=DAY, based_on=library.pointer().version, why="t", names=names)


def waiting(one: LearnedName) -> Waiting:
    return Waiting(id=entry_id(one), word=one.word, typed=one.typed, country=one.country, target=one.target,
                   everywhere=one.stage == "everywhere", since=DAY, paper={})


@pytest.fixture
def library(tmp_path) -> Library:
    return Library(LocalBlobs(tmp_path), for_a_person=True)


def live(library: Library) -> list[tuple]:
    return [(n.typed, n.country, n.stage, n.percent) for n in library.live().names]


# --- what one yes covers ------------------------------------------------------------------------------

@pytest.mark.parametrize("other", [
    name("e-tail"), name(country="Canada"), name(target=BIKES), name(country=None),
    name(country=None, stage="trial", percent=25)])
def test_a_yes_covers_no_other_spelling_place_or_meaning(library, other):
    approve(library, name())
    assert library.yeses().covers(name())
    assert library.yeses().covers(name(stage="trial", percent=25))            # the same word, a smaller stage
    assert not library.yeses().covers(other)
    with pytest.raises(NotApproved):
        library.release(version(library, name(), other))
    assert library.live().names == () and library.numbers() == [0]            # nothing is even stored


def test_a_yes_for_questions_without_a_country_is_none_for_every_country(library):
    approve(library, name(country=None, stage="trial", percent=25))
    with pytest.raises(NotApproved):
        library.release(version(library, name(country=None, stage="everywhere")))


@pytest.mark.parametrize("by", ["", " ", "7", "?!"])
def test_a_yes_needs_somebodys_name(library, by):
    library.ask([waiting(name())])
    with pytest.raises(ValueError, match="name of the person"):
        library.say_yes(entry_id(name()), by=by, day=DAY, why="ours")
    assert library.yeses().found == []


# --- no way around it ---------------------------------------------------------------------------------

def test_no_stage_goes_live_without_a_yes(library):
    trials = [name(stage="trial", percent=percent) for percent in (25, 50)]
    for stage in (*trials, name(), name(country=None)):
        with pytest.raises(NotApproved):
            library.release(version(library, stage))
    assert library.pointer().version == 0


def test_a_version_that_was_stored_without_a_yes_cannot_be_reached_by_going_back(library):
    """Somebody, or an old release of the code, left a version file with a word nobody approved."""
    approve(library, name("lids"))
    stored = version(library, name(), name("lids")).model_copy(update={"version": 1})
    library.blobs.put("versions/000001.json", stored.model_dump_json().encode(), "application/json")
    library.roll_back(1, by="Asha", day=DAY, why="forward")
    assert live(library) == [("lids", "Australia", "country", 100)]


def test_a_dead_attempts_version_is_not_reused_after_a_no(library):
    class Dies(LocalBlobs):
        def replace(self, key, *args):
            if key == LIVE:
                raise ConnectionError("stopped before the pointer moved")
            return super().replace(key, *args)
    approve(library, name(), name("lids"))
    with pytest.raises(ConnectionError):
        Library(Dies(library.blobs.root)).release(version(library, name(), name("lids")))
    library.refuse("etail", "Australia", day=DAY, why="no")
    assert library.release(version(library, *library.allowed([name(), name("lids")]))) == 2
    assert live(library) == [("lids", "Australia", "country", 100)]


class NoComesDuringTheMove(LocalBlobs):
    """A person says no after the move has read the yeses and before the pointer is written."""

    def replace(self, key, *args):
        if key == LIVE and not getattr(self, "said", False):
            self.said = True
            Library(LocalBlobs(self.root)).refuse("etail", "Australia", day=DAY, why="no")
        return super().replace(key, *args)


def test_a_no_in_the_middle_of_a_release_wins(library):
    approve(library, name())
    Library(NoComesDuringTheMove(library.blobs.root)).release(version(library, name()))
    assert live(library) == []


class NoComesBeforeTheMove(LocalBlobs):
    """A person says no after the version was stored and before the pointer moves."""

    def put_new(self, key, *args):
        done = super().put_new(key, *args)
        Library(LocalBlobs(self.root)).refuse("etail", "Australia", day=DAY, why="no")
        return done


def test_a_no_before_the_pointer_moves_stops_the_move(library):
    approve(library, name())
    with pytest.raises(NotApproved):
        Library(NoComesBeforeTheMove(library.blobs.root)).release(version(library, name()))
    assert library.pointer().moves == ()                                      # not live for a moment


def test_only_names_with_a_yes_are_allowed(library):
    approve(library, name())
    assert library.allowed([name(), name(country="Canada")]) == (name(),)


def test_only_one_function_moves_the_pointer_and_it_asks_for_the_yeses():
    """Whoever adds a second way to write ``live.json`` must meet this test."""
    package = Path(approvals.__file__).parent
    writers = []
    for file in package.glob("*.py"):
        for function in ast.walk(ast.parse(file.read_text("utf-8"))):
            if isinstance(function, ast.FunctionDef):
                calls = [call for call in ast.walk(function) if isinstance(call, ast.Call)
                         and isinstance(call.func, ast.Attribute) and call.func.attr in ("put", "put_new",
                                                                                           "replace")
                         and any(isinstance(arg, ast.Name) and arg.id == "LIVE" for arg in call.args)]
                writers += [(file.name, function.name)] * len(calls)
    assert writers == [("library.py", "_move")]


# --- a no ends the yes --------------------------------------------------------------------------------

def test_a_no_ends_the_yeses_of_every_spelling_there_and_the_one_for_every_country(library):
    names = [name(), name("e-tail"), name(country="Canada"), name(country=None)]
    approve(library, *names)
    library.release(version(library, *names))
    library.refuse("etail", "Australia", day=DAY, why="only our own shop")
    assert [yes.country for yes in library.yeses().found] == ["Canada"]
    assert live(library) == [("etail", "Canada", "country", 100)]


def test_a_no_everywhere_ends_every_yes(library):
    approve(library, name(), name(country="Canada"), name("lids"))
    library.refuse("E-Tail", None, day=DAY, why="no")
    assert [yes.word for yes in library.yeses().found] == ["lid"]


def test_a_word_taken_back_needs_a_new_yes(library):
    approve(library, name())
    library.release(version(library, name()))
    library.take_back("etail", "Australia", by="Asha", day=DAY, why="wrong")
    library.roll_back(1, by="Asha", day=DAY, why="forward again")
    assert live(library) == [] and library.yeses().found == []
    assert library.blocks().stops("etail", "Australia")                      # and it is still held


def test_after_allow_a_person_is_asked_again(library):
    approve(library, name())
    library.release(version(library, name()))
    library.hold([name()], day=DAY, why="its own users mean something else")  # the job cannot end a yes
    assert library.release(version(library, run="b-run")) == 2
    library.allow("etail", "Australia")
    assert library.yeses().found == [] and not library.blocks().stops("etail", "Australia")


def test_allow_does_not_take_away_a_live_word(library):
    approve(library, name())
    library.release(version(library, name(stage="trial", percent=25)))
    library.release(version(library, name(), run="b-run"))
    library.roll_back(1, by="Asha", day=DAY, why="smaller")
    library.allow("etail", "Australia")
    assert live(library) == [("etail", "Australia", "trial", 25)] and library.held() == []
    library.release(version(library, name(), run="c-run"))                    # the yes still covers it
    assert live(library) == [("etail", "Australia", "country", 100)]


# --- the words that wait ------------------------------------------------------------------------------

def test_an_answer_reaches_only_what_the_person_has_seen(library):
    library.ask([waiting(name())])
    seen = library.waiting()[0].id
    library.ask([waiting(name(target=BIKES))])                                # people mean something else now
    with pytest.raises(ValueError, match="no word waits"):
        library.say_yes(seen, by="Asha", day=DAY, why="ours")
    assert library.yeses().found == [] and len(library.waiting()) == 1


def test_a_word_that_got_another_meaning_after_the_yes_is_asked_about_again(library):
    library.ask([waiting(name())])
    library.say_yes(entry_id(name()), by="Asha", day=DAY, why="ours")
    library.ask([waiting(name())])                                            # answered: not asked again
    assert library.waiting() == []
    other = name(target=BIKES)
    library.ask([waiting(other)])                                             # but this is another question
    library.say_yes(library.waiting()[0].id, by="Asha", day=DAY, why="all bikes")
    assert library.yeses().covers(other) and not library.yeses().covers(name())


def test_a_yes_is_kept_with_who_when_and_why_and_makes_nothing_live(library):
    library.ask([waiting(name())])
    library.say_yes(entry_id(name()), by="Asha", day=DAY, why="our shops say it")
    (yes,) = library.yeses().found
    assert (yes.by, yes.day, yes.why, yes.target) == ("Asha", DAY, "our shops say it", ROADS)
    assert library.waiting() == [] and library.live().names == () and library.numbers() == [0]


def test_a_no_to_a_waiting_word_is_kept_and_it_is_not_asked_again(library):
    library.ask([waiting(name()), waiting(name("e-tail"))])
    library.say_no(entry_id(name()), by="Asha", day=DAY, why="only our own shop")
    assert library.waiting() == []                                            # the other spelling goes too
    assert library.refused()[0].why == "only our own shop (no by Asha)"
    library.ask([waiting(name())])                                            # a run that was going on
    assert library.waiting() == []


def test_a_no_to_every_country_leaves_the_countries_alone(library):
    trial = name(country=None, stage="trial", percent=25)
    names = [name(), name(country="Canada"), trial]
    approve(library, *names)
    library.release(version(library, *names))
    before = live(library)
    library.ask([waiting(name(country=None))])
    library.say_no(entry_id(name(country=None)), by="Asha", day=DAY, why="not in France")
    assert live(library) == before and library.waiting() == []
    library.ask([waiting(name(country=None))])
    assert library.waiting() == []


def test_a_no_to_a_word_without_a_country_leaves_the_countries_alone(library):
    approve(library, name())
    library.release(version(library, name()))
    trial = name(country=None, stage="trial", percent=25)
    library.ask([waiting(trial)])
    library.say_no(entry_id(trial), by="Asha", day=DAY, why="unclear")
    assert live(library) == [("etail", "Australia", "country", 100)]
    assert library.blocks().stops("etail", None)


def test_a_yes_never_replaces_the_yes_of_a_live_word(library):
    approve(library, name())
    library.release(version(library, name()))
    library.ask([])
    library._change("waiting.json", Waiting, add=[waiting(name(target=BIKES))])
    with pytest.raises(ValueError, match="another meaning"):
        library.say_yes(entry_id(name(target=BIKES)), by="Asha", day=DAY, why="ours")
    assert library.yeses().found == [yes_to(name())]


# --- the job cannot say yes ---------------------------------------------------------------------------

def test_only_a_persons_library_says_yes(library):
    library.ask([waiting(name())])
    for other in (Library(library.blobs), Library(library.blobs, for_a_person=False)):
        with pytest.raises(PermissionError):
            other.say_yes(entry_id(name()), by="Asha", day=DAY, why="ours")
    assert library.yeses().found == [] and library.blobs.get(YESES) is None


def test_only_the_command_line_asks_for_a_persons_library():
    package = Path(approvals.__file__).parent.parent
    asking = {file.name for file in package.rglob("*.py")
              for call in ast.walk(ast.parse(file.read_text("utf-8"))) if isinstance(call, ast.Call)
              and any(word.arg == "for_a_person" and getattr(word.value, "value", True) is True
                      for word in call.keywords)}
    assert asking == {"__main__.py"}


def test_the_files_hold_the_approvers_name_and_nobody_elses(library):
    library.ask([waiting(name())])
    library.say_yes(entry_id(name()), by="Asha", day=DAY, why="ours")
    (kept,) = json.loads(library.blobs.get(YESES))
    assert set(kept) == {"word", "typed", "country", "target", "everywhere", "by", "day", "why"}
