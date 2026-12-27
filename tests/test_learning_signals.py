"""What is saved about a person: a scrambled code, one word, a date. Nothing else (ADR-0046)."""

from __future__ import annotations

from agentic_reporting.learning.signals import KEEP_DAYS, KIND, Signal, Signals, person_code
from agentic_reporting.store.base import ORG
from agentic_reporting.store.memory import MemoryStore

NOW = 1_800_000_000.0


def signal(person: str = "a" * 24, typed: str = "sell-out", **more) -> Signal:
    return Signal(more.pop("event", "unknown"), typed, person, "2027-01-15", **more)


def test_the_code_is_the_same_for_the_same_person_and_needs_the_key():
    assert person_code("asha", "key one") == person_code("asha", "key one")
    assert person_code("asha", "key one") != person_code("ravi", "key one")
    # whoever has the table and a list of user ids, but not the key, cannot make the code
    assert person_code("asha", "key one") != person_code("asha", "key two")
    assert "asha" not in person_code("asha", "key one")


def test_a_record_holds_these_fields_and_no_others():
    store = MemoryStore(clock=lambda: NOW)
    Signals(store).save(signal(country="France", event="meant", meaning="metric:reseller_sales"), NOW)
    (_, body), = store.query(ORG, KIND)
    assert body == {"event": "meant", "typed": "sell-out", "word": "sell out", "person": "a" * 24,
                    "day": "2027-01-15", "meaning": "metric:reseller_sales", "country": "France"}


def test_one_person_who_repeats_a_word_is_one_record():
    signals = Signals(MemoryStore(clock=lambda: NOW))
    for typed in ("sell-out", "Sell-Out", "sell out"):
        signals.save(signal(typed=typed), NOW)
    assert len(signals.read_all()) == 1


def test_a_record_ends_after_ninety_days():
    clock = [NOW]
    signals = Signals(MemoryStore(clock=lambda: clock[0]))
    signals.save(signal(), NOW)
    clock[0] = NOW + (KEEP_DAYS - 1) * 86400
    assert len(signals.read_all()) == 1
    clock[0] = NOW + (KEEP_DAYS + 1) * 86400
    assert signals.read_all() == []


def test_every_record_is_read_and_forgetting_takes_one_person_only():
    signals = Signals(MemoryStore(clock=lambda: NOW))
    for number in range(450):                                 # more than two pages of the store
        signals.save(signal(person=f"{number % 3}" * 24, typed=f"word{'x' * number}"), NOW)
    assert len(signals.read_all()) == 450
    assert signals.forget("1" * 24) == 150
    assert {s.person for s in signals.read_all()} == {"0" * 24, "2" * 24}
