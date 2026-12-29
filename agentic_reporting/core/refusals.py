"""The three ways the tower says no, in words a person can read. The routes turn each into HTTP.

    raise LimitReached("Today's replays for visitors are used up. They start again at 00:00 UTC.")

The message is shown as it is, so it holds no id of another person and no detail of the system.
"""

from __future__ import annotations


class NotFound(LookupError):
    """There is no such thing, or it is not the caller's: both get the same answer (404)."""


class NotNow(ValueError):
    """The thing is not in a state that allows this, such as a case that is already decided (409)."""


class LimitReached(RuntimeError):
    """A daily cap or a rate limit is used up (429)."""
