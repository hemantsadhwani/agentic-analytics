"""What can go wrong when the sales assistant asks the demand-planning agent. Plain words only:
no exception here ever carries a token, a secret, a user id or the agent's own text."""

from __future__ import annotations


class AgentUnavailable(Exception):
    """The agent could not be reached, its card failed the pin, or it answered in a way we do
    not understand."""


class AgentRefused(Exception):
    """The agent answered 400, 401 or 403. ``code`` is its ``error`` field (403), else a code
    of ours: ``not_signed_in`` (401), ``finished`` (400: the task has already ended),
    ``bad_request`` (any other 400)."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"the demand agent refused: HTTP {status} {code}")
        self.status, self.code = status, code


class AgentNotFound(Exception):
    """The agent has no task by that id."""


class NotAvailable(Exception):
    """The feature is off here (``DEMAND_ENABLED``) or the agent's card failed its check."""


class NoSuchReview(Exception):
    """The sales assistant knows no review by that id."""


class DailyLimit(Exception):
    """This person has opened today's most reviews through the sales assistant."""
