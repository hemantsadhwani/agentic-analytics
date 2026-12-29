"""The step ``review``: the demand agent, another team's agent, looks at the forecast that missed (A2A).

The tower asks as ``system:tower``, with no person (ADR-0036). "Keep" and "watch" are complete at once.
"Raise it at the next model review" waits for a demand planner's sign-off, on the demand agent's own side.
The case does not wait for that: it goes on with the verdict and says that the sign-off is still open.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from agentic_reporting.core.demand_review import NotAvailable, ReviewAsk, Reviews
from agentic_reporting.core.demand_review.errors import AgentNotFound, AgentRefused, AgentUnavailable
from agentic_reporting.core.demand_review.tower import NOBODY, ask_for_tower
from agentic_reporting.core.demand_review.views import FINISHED, ReviewView
from agentic_reporting.workflows.tower.records import Case, Review, Verdict
from agentic_reporting.workflows.tower.sighting import Fact

LOOK_AGAIN_SECONDS = 3.0
MOST_LOOKS = 60                         # three minutes; a review took 45 s on a cold start
NO_ANSWER = "The demand agent did not answer, so the case goes on without its review."
SAID: dict[Verdict, str] = {
    "keep": "The forecast can stay as it is.",
    "watch": "Watch this forecast for another month.",
    "re_evaluate": "Raise this forecast at the next model review."}
WAITS = "A demand planner has not signed this yet. The case goes on."
SIGNED = "A demand planner has signed it."


@dataclass(frozen=True)
class Answer:
    """What came back: one line for the board, the review when there is a verdict, and what its note cost.
    A review that answers another case as well costs only the one that asked for it."""
    said: str
    review: Review | None = None
    cost_usd: float = 0.0


def ask(reviews: Reviews | None, case: Case, sleep: Callable[[float], None]) -> Answer:
    """Ask for a review of the case's series and month, and wait for the verdict. It never stops the case:
    a refusal, or no answer, is an answer without a review."""
    if reviews is None:
        return Answer("The demand agent is switched off here, so the case goes on without its review.")
    try:
        view = ask_for_tower(reviews, ReviewAsk(case.series, case.month, trace_id=case.trace_id))
        for _ in range(MOST_LOOKS):
            if view.verdict is not None or view.state in FINISHED:
                break
            sleep(LOOK_AGAIN_SECONDS)
            view = reviews.one(view.id, NOBODY)
    except (NotAvailable, AgentUnavailable, AgentRefused, AgentNotFound):
        return Answer(NO_ANSWER)
    return _answer_of(view, asked_here=view.trace_id == case.trace_id)


def _answer_of(view: ReviewView, asked_here: bool) -> Answer:
    if view.verdict is None:
        return Answer(f"The demand agent refused: {view.refusal.message}" if view.refusal else NO_ANSWER)
    verdict = view.verdict.verdict
    said = [SAID[verdict]]
    if verdict == "re_evaluate":
        said.append(SIGNED if view.sign_off else WAITS)
    facts = [Fact(name="forecast_model", value=view.verdict.champion, unit="text")]
    return Answer(" ".join(said), Review(review_id=view.id, verdict=verdict, facts=facts),
                  view.verdict.cost_usd if asked_here else 0.0)
