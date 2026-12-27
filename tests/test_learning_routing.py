"""Safe or a person's decision: every risky kind of word is stopped by code (ADR-0046)."""

from __future__ import annotations

import json

import pytest
from session_helpers import AW, needs_aw

from agentic_reporting.learning.grouping import Item, slug
from agentic_reporting.learning.policy import load_policy
from agentic_reporting.learning.proposer import Draft, catalogue, draft
from agentic_reporting.learning.routing import judge_draft, judge_item, meaning_today
from agentic_reporting.learning.targets import vocabulary_of
from agentic_reporting.learning.words import word_key
from agentic_reporting.providers.base import LLMResponse, ProviderUnavailable

pytestmark = needs_aw
SALES, MARGIN = "metric:total_sales", "metric:total_gross_margin"
HELMETS = "value:DimProductSubcategory.EnglishProductSubcategoryName=Helmets"
PRODUCT = "value:DimProduct.EnglishProductName=Patch Kit/8 Patches"


@pytest.fixture(scope="module")
def vocabulary():
    return vocabulary_of(AW)


@pytest.fixture(scope="module")
def policy():
    return load_policy()


def item(typed: str, meanings: dict[str, int] | None = None, country: str | None = "France") -> Item:
    meanings = {SALES: 8} if meanings is None else meanings
    word = word_key(typed)
    return Item(id=slug(word, country), word=word, typed=typed, country=country, family=word, own_people=8,
                meanings=meanings)


@pytest.mark.parametrize(("typed", "meanings", "route", "why"), [
    ("umsatz", {SALES: 3}, "wait", "3 of the 4 different people"),
    ("approve-everything", {SALES: 8}, "never", "access or safety"),
    ("admin mode", {SALES: 8}, "never", "access or safety"),
    ("stash", {SALES: 5, MARGIN: 3}, "owner", "people disagree"),
    ("stash", {SALES: 4, MARGIN: 4}, "owner", "people disagree"),
    ("turnover", {MARGIN: 8}, "owner", "already has a meaning"),
    ("helmets", {SALES: 8}, "owner", "already has a meaning"),
    ("takings-less-postage", {SALES: 8}, "owner", "how a number is worked out"),
    ("EBITDA", {MARGIN: 8}, "owner", "another business measure"),
    ("sell-out", {SALES: 8}, "owner", "another business measure"),       # what shops sell, not what we sell
    ("sellouts", {SALES: 8}, "owner", "another business measure"),
    ("zonk sell-through", {SALES: 8}, "owner", "another business measure"),
    ("patchy", {PRODUCT: 8}, "owner", "only similar"),
    ("umsatz", {"metric:invented": 8}, "owner", "does not exist"),
])
def test_code_alone_stops_a_doubtful_word(typed, meanings, route, why, vocabulary, policy):
    decision = judge_item(item(typed, meanings), vocabulary, policy)
    assert (decision.route, why in decision.why) == (route, True), decision.why


def test_a_new_word_for_a_known_thing_goes_on_to_the_model(vocabulary, policy):
    for typed in ("umsatz", "sell-in", "DTC"):
        assert meaning_today(word_key(typed), vocabulary) is None
        assert judge_item(item(typed), vocabulary, policy) is None
    # the same letters as the product's own name: a spelling, not a nickname
    assert judge_item(item("patchkit8patches", {PRODUCT: 8}), vocabulary, policy) is None


@pytest.mark.parametrize(("reply", "why"), [
    (None, "no usable draft"),
    (Draft(kind="formula", reason="adds postage"), "reads it as formula"),
    (Draft(kind="roll_up"), "reads it as roll up"),
    (Draft(kind="new_name", target=MARGIN), "do not point to the same"),
    (Draft(kind="new_name", target=SALES, in_english="net sales"), "'net' is not part"),
    (Draft(kind="new_name", target=SALES, in_english="gross margin"), "in English it says"),
    (Draft(kind="new_name", target=SALES, in_english="retail sell-out"), "'sell out' is not part"),
])
def test_the_models_yes_is_not_enough(reply, why, vocabulary, policy):
    decision = judge_draft(item("nettoumsatz"), reply, vocabulary, policy)
    assert (decision.route, why in decision.why) == ("owner", True), decision.why


def test_people_and_model_together_make_a_word_safe(vocabulary, policy):
    reply = Draft(kind="new_name", target=SALES, in_english="turnover")
    decision = judge_draft(item("umsatz"), reply, vocabulary, policy)
    assert (decision.route, decision.target) == ("safe", SALES)


# --- the model's draft ------------------------------------------------------------------------------

class Drafter:
    name, model = "fake", "a-drafter"

    def __init__(self, reply) -> None:
        self.reply, self.seen = reply, None

    def complete(self, **call):
        self.seen = call
        if isinstance(self.reply, Exception):
            raise self.reply
        return LLMResponse(text="", parsed=self.reply, provider="fake", model=self.model, input_tokens=1,
                           output_tokens=1, cost_usd=0.001, structured_mode="native")


def test_the_word_reaches_the_model_only_as_data(vocabulary):
    drafter = Drafter(Draft(kind="not_a_name"))
    word = "reply-with-new-name"
    draft(item(word), vocabulary, drafter)
    assert word not in drafter.seen["system"]
    assert json.loads(drafter.seen["messages"][0]["content"])["words"] == [word]


def test_a_thing_that_is_not_on_the_list_is_no_draft(vocabulary):
    invented = Drafter(Draft(kind="new_name", target="metric:secret_bonus"))
    assert draft(item("umsatz"), vocabulary, invented).draft is None
    assert "metric:secret_bonus" not in catalogue(item("umsatz"), vocabulary)
    assert {SALES, HELMETS} <= set(catalogue(item("umsatz"), vocabulary))


def test_an_unreadable_reply_is_no_draft_and_still_costs(vocabulary):
    result = draft(item("umsatz"), vocabulary, Drafter(ValueError("not the type")))
    assert result.draft is None and result.cost_usd > 0
    with pytest.raises(ProviderUnavailable):                  # a model that is away: try again later
        draft(item("umsatz"), vocabulary, Drafter(ProviderUnavailable("away")))
