"""Counting different people, joining spellings, and who sees a name next (ADR-0046)."""

from __future__ import annotations

from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.learning.grouping import group, uses_of
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.rollout import everywhere, moves
from agentic_reporting.learning.signals import Signal
from agentic_reporting.learning.words import word_key

SETTINGS = load_policy().settings
A, B = "metric:reseller_sales", "metric:internet_sales"
SINCE = "2027-02-01"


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

class SameForAll:
    """An embedder that finds all words the same: only the people can keep two words apart."""

    def embed_with_cost(self, texts, *, kind):
        return [[1.0, 0.0] for _ in texts], 0.0


def test_two_spellings_are_one_item_and_a_person_counts_once():
    signals = said("meant", "sell-out", people(5)) + said("meant", "sellout", people(3, start=4))
    (item,), _ = group([*uses_of(signals).values()], SameForAll(), SETTINGS)
    assert (item.people, item.meanings) == (7, {A: 7})
    assert [spelling.typed for spelling in item.spellings] == ["sell-out", "sellout"]


def test_near_words_with_different_meanings_or_countries_stay_apart():
    signals = (said("meant", "sell-out", people(5)) + said("meant", "sell-in", people(5), B)
               + said("meant", "sell-out", people(5), country="Canada"))
    items, _ = group([*uses_of(signals).values()], SameForAll(), SETTINGS)
    assert sorted((item.spellings[0].typed, item.country) for item in items) == [
        ("sell-in", "France"), ("sell-out", "Canada"), ("sell-out", "France")]


def test_somebody_who_meant_two_things_counts_for_none():
    signals = said("meant", "sell-out", people(5)) + said("meant", "sellout", people(1), B)
    items, _ = group([*uses_of(signals).values()], FakeEmbedder(), SETTINGS)
    assert sum(item.meanings.get(A, 0) for item in items) == 5


# --- who sees it next -------------------------------------------------------------------------------

def test_enough_different_people_make_it_wider():
    uses = uses_of(said("used", "sell-out", people(2)) + said("meant", "sell-out", people(6)))
    (move,) = moves([released()], uses, SETTINGS)
    assert (move.after.stage, move.after.percent, move.after.people) == ("country", 100, 6)


def test_time_alone_never_makes_it_wider_than_the_last_trial_step():
    (move,) = moves([released()], {}, SETTINGS)
    assert (move.after.stage, move.after.percent) == ("trial", 50)
    assert moves([released(percent=50)], {}, SETTINGS) == []


def test_spellings_share_their_people():
    uses = uses_of(said("used", "etail", people(1)) + said("used", "e-tail", people(1, start=1))
                   + said("meant", "etail", people(4)) + said("meant", "e-tail", people(3, start=4)))
    names = [released("etail", item="etail"), released("e-tail", item="etail")]
    assert {move.after.stage for move in moves(names, uses, SETTINGS)} == {"country"}
    apart = [released("etail", item="etail"), released("e-tail", item="e tail")]
    assert {move.after.stage for move in moves(apart, uses, SETTINGS)} == {"trial"}


def test_a_name_its_own_users_correct_is_taken_back():
    uses = uses_of(said("used", "sell-out", people(8)) + said("corrected", "sell-out", people(2), B))
    (move,) = moves([released(stage="country", percent=100)], uses, SETTINGS)
    assert move.after is None and "2 of 8" in move.why
    one = uses_of(said("used", "sell-out", people(8)) + said("corrected", "sell-out", people(1), B))
    assert moves([released(stage="country", percent=100)], one, SETTINGS) == []


def test_everywhere_needs_two_countries_and_nobody_against():
    settled = [released(stage="country", percent=100, people=6),
               released(stage="country", percent=100, people=6, country="Canada")]
    (move,) = everywhere(settled, {}, SETTINGS, "2027-03-01")
    assert (move.after.country, move.after.stage, move.after.people) == (None, "everywhere", 12)
    against = uses_of(said("meant", "sell-out", people(1), B, country="Australia"))
    assert everywhere(settled, against, SETTINGS, "2027-03-01") == []
    assert everywhere(settled[:1], {}, SETTINGS, "2027-03-01") == []


def test_a_trial_is_a_steady_share_of_signed_in_people():
    who = people(2000)
    seen = [person for person in who if released().seen_by(person)]
    assert 0.2 < len(seen) / len(who) < 0.3
    assert set(seen) <= {person for person in who if released(percent=50).seen_by(person)}
    assert not released().seen_by(None) and not released().seen_by("anonymous")
