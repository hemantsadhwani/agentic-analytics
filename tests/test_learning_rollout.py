"""Counting different people, joining spellings, and who sees a name next (ADR-0046)."""

from __future__ import annotations

from agentic_reporting.learning.grouping import group, uses_of
from agentic_reporting.learning.library import Blocks
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.rollout import everywhere, moves
from agentic_reporting.learning.signals import Signal
from agentic_reporting.learning.words import word_key

SETTINGS = load_policy().settings
A, B = "metric:reseller_sales", "metric:internet_sales"
SINCE = "2027-02-01"
FREE = Blocks([], [])                  # nothing is held and nothing is refused


def people(count: int, start: int = 0) -> list[str]:
    return [f"{number:024d}" for number in range(start, start + count)]


def said(event: str, typed: str, who: list[str], meaning: str | None = A,
         country: str | None = "France") -> list[Signal]:
    return [Signal(event, typed, person, "2027-02-10", meaning, country) for person in who]


def released(typed: str = "sell-out", **more) -> LearnedName:
    fields = {"word": word_key(typed), "typed": typed, "target": A, "country": "France", "stage": "trial",
              "percent": 25, "people": 5, "since": SINCE, "item": "sell out"} | more
    return LearnedName(**fields)


# --- grouping ---------------------------------------------------------------------------------------

def test_two_spellings_share_their_people_and_a_person_counts_once():
    signals = said("meant", "sell-out", people(5)) + said("meant", "sellout", people(3, start=4))
    items = group([*uses_of(signals).values()], SETTINGS)
    assert [(item.typed, item.own_people, item.meanings, item.family) for item in items] == [
        ("sell-out", 5, {A: 7}, "sell out"), ("sellout", 3, {A: 7}, "sell out")]


def test_near_words_with_different_meanings_or_countries_stay_apart():
    signals = (said("meant", "sell-out", people(5)) + said("meant", "sell-in", people(5), B)
               + said("meant", "sell-out", people(5), country="Canada"))
    items = group([*uses_of(signals).values()], SETTINGS)
    assert sorted((item.typed, item.country) for item in items) == [
        ("sell-in", "France"), ("sell-out", "Canada"), ("sell-out", "France")]


def test_somebody_who_meant_two_things_counts_for_none():
    signals = said("meant", "sell-out", people(5)) + said("meant", "sellout", people(1), B)
    items = group([*uses_of(signals).values()], SETTINGS)
    assert {item.typed: item.meanings.get(A, 0) for item in items} == {"sell-out": 5, "sellout": 0}


def test_somebody_who_meant_two_things_by_two_spellings_counts_for_none():
    signals = (said("meant", "sell-out", people(6)) + said("meant", "sellout", people(5, start=5))
               + said("meant", "sellout", people(1), B))
    items = group([*uses_of(signals).values()], SETTINGS)
    assert [item.meanings for item in items] == [{A: 9}, {A: 9}]


# --- who sees it next -------------------------------------------------------------------------------

def test_enough_different_people_make_it_wider():
    uses = uses_of(said("used", "sell-out", people(2)) + said("meant", "sell-out", people(6)))
    (move,) = moves([released()], uses, SETTINGS, FREE)
    assert (move.after.stage, move.after.percent, move.after.people) == ("country", 100, 6)


def test_time_alone_never_makes_it_wider():
    assert moves([released()], {}, SETTINGS, FREE) == []
    before = uses_of(said("meant", "sell-out", people(5)))             # the people it was released on
    same_day = [released(since="2027-02-10")]
    assert moves(same_day, before, SETTINGS, FREE) == []


def test_a_trial_widens_when_two_people_say_the_word_again():
    (move,) = moves([released()], uses_of(said("meant", "sell-out", people(2))), SETTINGS, FREE)
    assert (move.after.stage, move.after.percent) == ("trial", 50)
    one = uses_of(said("meant", "sell-out", people(1)))
    assert moves([released()], one, SETTINGS, FREE) == []
    again = uses_of(said("meant", "sell-out", people(5)))
    (last,) = moves([released(percent=50)], again, SETTINGS, FREE)
    assert (last.after.stage, last.after.percent) == ("trial", 100)
    assert moves([released(percent=100)], again, SETTINGS, FREE) == []         # nobody has used it yet


def test_spellings_share_their_people():
    uses = uses_of(said("used", "etail", people(1)) + said("used", "e-tail", people(1, start=1))
                   + said("meant", "etail", people(4)) + said("meant", "e-tail", people(3, start=4)))
    names = [released("etail", item="etail"), released("e-tail", item="etail")]
    assert {move.after.stage for move in moves(names, uses, SETTINGS, FREE)} == {"country"}
    apart = [released("etail", item="etail"), released("e-tail", item="e tail")]
    assert {move.after.stage for move in moves(apart, uses, SETTINGS, FREE)} == {"trial"}


def test_a_spelling_without_people_of_its_own_does_not_move_up():
    uses = uses_of(said("used", "etail", people(2)) + said("meant", "etail", people(8)))
    names = [released("etail", item="etail"), released("e-tail", item="etail")]
    assert [move.before.typed for move in moves(names, uses, SETTINGS, FREE)] == ["etail"]


def test_a_name_its_own_users_correct_is_taken_back():
    uses = uses_of(said("used", "sell-out", people(8)) + said("corrected", "sell-out", people(2), B))
    (move,) = moves([released(stage="country", percent=100)], uses, SETTINGS, FREE)
    assert move.after is None and "2 of 8" in move.why and move.meant_instead == {B: 2}
    one = uses_of(said("used", "sell-out", people(8)) + said("corrected", "sell-out", people(1), B))
    assert moves([released(stage="country", percent=100)], one, SETTINGS, FREE) == []


def test_an_objection_to_one_spelling_leaves_the_other_alone():
    uses = uses_of(said("used", "etail", people(8)) + said("corrected", "e-tail", people(3), B))
    names = [released(typed, item="etail", stage="country", percent=100) for typed in ("etail", "e-tail")]
    (move,) = moves(names, uses, SETTINGS, FREE)
    assert (move.before.typed, move.after) == ("e-tail", None)


def test_everywhere_needs_two_countries_twelve_people_and_nobody_against():
    settled = [released(stage="country", percent=100, people=6),
               released(stage="country", percent=100, people=6, country="Canada")]
    signals = said("used", "sell-out", people(6)) + said("used", "sell-out", people(6, 6), country="Canada")
    (move,) = everywhere(settled, uses_of(signals), SETTINGS, FREE, "2027-03-01")
    assert (move.after.country, move.after.stage, move.after.people) == (None, "everywhere", 12)
    against = uses_of(signals + said("meant", "sell-out", people(1), B, country="Australia"))
    assert everywhere(settled, against, SETTINGS, FREE, "2027-03-01") == []
    assert everywhere(settled[:1], uses_of(signals), SETTINGS, FREE, "2027-03-01") == []
    assert everywhere(settled, {}, SETTINGS, FREE, "2027-03-01") == []        # the counts of old runs


def test_a_trial_is_a_steady_share_of_signed_in_people():
    who = people(2000)
    seen = [person for person in who if released().seen_by(person)]
    assert 0.2 < len(seen) / len(who) < 0.3
    assert set(seen) <= {person for person in who if released(percent=50).seen_by(person)}
    assert not released().seen_by(None) and not released().seen_by("anonymous")


def test_a_word_with_enough_people_for_a_yes_has_enough_for_its_country():
    """Otherwise a person says yes to a word that then stays a trial for good."""
    assert SETTINGS.country_people <= SETTINGS.min_people
