"""The planner's note (``demand_agent/note.py``, ADR-0036): a model writes it, code checks it.

Scripted providers stand in for the model: each returns the next note in its script (or
raises). No network, no key.
"""

from __future__ import annotations

import json

import pytest

from agentic_reporting.core.providers import LLMResponse
from demand_agent import rules
from demand_agent.note import Note, NoteFake, check_note, fake_note, sentences, write_note

ALLOWED = {"11505", "9662", "19.1", "2013", "2.3", "8.4", "80", "10784", "20197", "5", "5.0"}
GOOD = ("The June 2013 forecast was 11,505 units and the actual was 9,662, 19.1% over. That miss "
        "is 2.3 times the typical one-month miss on this series. Verdict: watch this series.")
FACTS = {"series": "total", "month": "June 2013", "verdict": "watch",
         "verdict_phrase": "watch this series", "forecast_units": 11505, "actual_units": 9662,
         "miss_pct": 19.1, "direction": "over", "times_typical": 2.3, "best_other": "auto_ets"}
FALLBACK = ["The forecast was 11,505 units.", "Verdict: watch this series."]


class Scripted:
    """Answers each call with the next item: a note's text, None (no parsed note) or an error."""

    name, model = "scripted", "scripted-1"

    def __init__(self, *script: object, cost: float = 0.001, api_calls: int = 1) -> None:
        self.script, self.cost, self.api_calls = list(script), cost, api_calls
        self.seen: list[dict] = []

    def complete(self, *, system: str, messages: list[dict], max_tokens: int,
                 schema=None, cache_system: bool = True) -> LLMResponse:
        self.seen.append({"system": system, "messages": messages, "schema": schema,
                          "max_tokens": max_tokens})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        parsed = Note(text=item) if isinstance(item, str) else None
        return LLMResponse(text=json.dumps({"text": item}), parsed=parsed, provider=self.name,
                           model=self.model, input_tokens=100, output_tokens=20,
                           cost_usd=self.cost, structured_mode="native", api_calls=self.api_calls)


# --- the check ---------------------------------------------------------------------------------

def test_a_good_note_passes() -> None:
    assert check_note(GOOD, "watch", ALLOWED) == []


def test_numbers_with_separators_signs_and_percent_signs_pass_if_allowed() -> None:
    assert check_note("Over by 19.1%, from 11,505 to -9,662. Verdict: watch this series.",
                      "watch", ALLOWED) == []


@pytest.mark.parametrize(("text", "problem"), [
    (GOOD.replace("19.1%", "19.2%"), "the number 19.2 is not one of the review's figures"),
    (GOOD.replace("11,505", "11,500"), "the number 11,500 is not one of the review's figures"),
    (GOOD + " ", None),
    (GOOD.replace("That miss is", "That miss is due to a promotion and"), 'it gives a cause ("due to")'),
    (GOOD.replace("That miss", "Because of weather, that miss"), 'it gives a cause ("because")'),
    (GOOD.replace("Verdict:", "The model was retrained. Verdict:"),
     "it says something was or will be changed; the agent changes nothing"),
    (GOOD.replace("Verdict:", "We will update the forecast; verdict:"),
     "it says something was or will be changed; the agent changes nothing"),
    (GOOD.replace("watch this series", "keep the champion"),
     'it does not say the verdict "watch this series"'),
    (GOOD.replace("watch this series", "keep the champion"),
     'it names another verdict ("keep the champion")'),
    (GOOD + " Raise it later if needed.",
     'it names another verdict ("raise this series at the next model review")'),
    (GOOD + " Nothing else.", "4 sentences; at most 3"),
    ("Verdict: watch this series. " + "word " * 80 + ".", "85 words; at most 80"),
    ("   ", "the note is empty"),
])
def test_each_rule_of_the_check(text: str, problem: str | None) -> None:
    problems = check_note(text, "watch", ALLOWED)
    if problem is None:
        assert problems == []
    else:
        assert problem in problems, problems


def test_sentences_are_counted_by_their_ends() -> None:
    assert sentences("One. Two! Three?") == 3
    assert sentences("One. Two") == 2                # an unfinished last sentence counts
    assert sentences("It was 19.1% over.") == 1      # a decimal point is not an end
    assert sentences("") == 0
    assert rules.NOTE_MAX_SENTENCES == 3 and rules.NOTE_MAX_WORDS == 80


# --- write_note: one call, one repair, then code -------------------------------------------------

def test_a_good_first_note_is_the_models() -> None:
    p = Scripted(GOOD)
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert (w.text, w.source, w.calls) == (GOOD, "model", 1)
    assert w.input_tokens == 100 and w.output_tokens == 20 and w.cost_usd == pytest.approx(0.001)
    assert w.attempts == [{"text": GOOD, "problems": []}]
    sent = p.seen[0]
    assert sent["schema"] is Note
    assert '"verdict_phrase": "watch this series"' in sent["messages"][0]["content"]
    assert "watch this series" in sent["system"] and "{" not in sent["system"].split("JSON only")[0]


def test_a_failed_note_gets_one_repair_with_its_problems_quoted() -> None:
    bad = GOOD.replace("19.1%", "19.7%")
    p = Scripted(bad, GOOD)
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert (w.text, w.source, w.calls) == (GOOD, "model", 2)
    repair = p.seen[1]["messages"][0]["content"]
    assert "REPAIR" in repair and "the number 19.7 is not one of the review's figures" in repair
    assert f"Previous note: {bad}" in repair
    assert "REPAIR" not in p.seen[0]["messages"][0]["content"]
    assert w.cost_usd == pytest.approx(0.002)


def test_two_failures_fall_back_to_the_codes_reasons() -> None:
    p = Scripted(GOOD + " It was caused by rain.", GOOD.replace("watch", "keep"), GOOD)
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert w.source == "code" and w.text == " ".join(FALLBACK)
    assert w.calls == 2 and len(p.script) == 1          # never a third call
    assert all(a["problems"] for a in w.attempts)


def test_a_provider_that_raises_gives_the_code_note() -> None:
    p = Scripted(RuntimeError("throttled\nsecret detail on line two"))
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert w.source == "code" and w.text == " ".join(FALLBACK) and w.calls == 0
    assert w.attempts == [{"error": "RuntimeError: throttled"}]


def test_a_repair_call_that_raises_gives_the_code_note() -> None:
    p = Scripted("Too short.", TimeoutError("slow"))
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert w.source == "code" and w.calls == 1 and w.attempts[-1] == {"error": "TimeoutError: slow"}


def test_no_parsed_note_gives_the_code_note_without_a_repair() -> None:
    p = Scripted(None, GOOD)
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert w.source == "code" and w.calls == 1 and len(p.script) == 1


def test_calls_and_cost_are_counted_from_each_response() -> None:
    p = Scripted("bad", GOOD, cost=0.0025, api_calls=2)     # a provider that repaired inside
    w = write_note(p, FACTS, "watch", ALLOWED, FALLBACK)
    assert w.calls == 4 and w.cost_usd == pytest.approx(0.005)
    assert (w.input_tokens, w.output_tokens) == (200, 40)


def test_whitespace_in_a_note_is_collapsed_before_the_check() -> None:
    w = write_note(Scripted(GOOD.replace(". ", ".\n\n  ")), FACTS, "watch", ALLOWED, FALLBACK)
    assert w.text == GOOD and w.source == "model"


# --- the offline model -----------------------------------------------------------------------

@pytest.mark.parametrize("verdict", ["keep", "watch", "re_evaluate"])
def test_the_fake_model_writes_a_note_that_passes(verdict: str) -> None:
    facts = {**FACTS, "verdict": verdict, "verdict_phrase": rules.PHRASES[verdict]}
    fake = NoteFake()
    w = write_note(fake, facts, verdict, ALLOWED, FALLBACK)
    assert w.source == "model" and w.calls == 1 and fake.calls == 1 and w.cost_usd == 0.0
    assert w.text == fake_note(facts)


def test_the_fake_model_without_a_typical_miss_names_the_best_other_model() -> None:
    text = fake_note({**FACTS, "times_typical": None})
    assert "auto_ets" in text and "typical" not in text


# --- found in the first real run (16 Dec 2026) ------------------------------------------------------

@pytest.mark.parametrize("text", [
    "The champion performed within the 80% band of 218 to 763 units. Keep the champion.",
    "The actual stayed inside the band. Keep the champion.",
])
def test_a_note_that_puts_the_actual_inside_the_band_is_refused(text: str) -> None:
    """Every number in such a note can be true, so only this rule catches it."""
    from demand_agent.note import check_note
    problems = check_note(text, "keep", {"80", "218", "763"})
    assert any("within or inside the band" in p for p in problems), problems


def test_outside_the_band_is_a_fine_thing_to_say() -> None:
    from demand_agent.note import check_note
    text = "The actual fell outside the 80% band of 218 to 763 units. Keep the champion."
    assert check_note(text, "keep", {"80", "218", "763"}) == []
