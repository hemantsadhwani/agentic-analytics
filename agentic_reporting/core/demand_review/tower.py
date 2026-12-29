"""A review that the Sales Control Tower asks for (ADR-0036, amended 29 Dec 2026). No person asks.

    view = ask_for_tower(reviews, ReviewAsk("total", "2013-06", trace_id=case.trace_id))
    view.verdict.verdict        # once the agent is done: read it again with reviews.one(view.id, Viewer())

The request carries one token, with the scope ``review.request.tower``. The agent writes down
``system:tower`` as the asker. A demand planner signs such a review on the same page as any other.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from agentic_reporting.core.demand_review.errors import NotAvailable
from agentic_reporting.core.demand_review.links import iso
from agentic_reporting.core.demand_review.views import FINISHED, ReviewView, Viewer

if TYPE_CHECKING:
    from agentic_reporting.core.demand_review import ReviewAsk, Reviews

NOBODY = Viewer()                       # the tower may see what every visitor may see


def ask_for_tower(reviews: Reviews, ask: ReviewAsk) -> ReviewView:
    """Ask the agent, or get the review that answers already: one of the same series and month that runs,
    that waits for a planner, or that was asked for today and is complete, whoever asked. So replays of
    one month all day do not use up the agent's daily cap."""
    if not reviews.available():
        raise NotAvailable("the demand agent is not available")
    known = reviews.links.find(ask.series_id, ask.period)
    if known is not None:
        known = reviews.refresh(known)
        today = known["created_at"][:10] == iso(reviews.clock())[:10]
        if known["state"] not in FINISHED or (known["state"] == "completed" and today):
            return reviews.show(known, NOBODY)
    task, link = reviews.send(ask, None)
    other = reviews.duplicate_of(task)
    record = reviews.adopt(replace(link, task_id=other)) if other else None
    if record is None:
        view, who = reviews.build(task, link)
        record = reviews.links.save(link, view, who)
        reviews.links.point(link)
    return reviews.show(record, NOBODY)
