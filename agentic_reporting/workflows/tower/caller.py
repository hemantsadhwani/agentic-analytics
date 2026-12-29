"""Who calls the tower, and which cases that person may see and decide.

A signed-in person owns ``u:<id>``. A visitor owns ``u:visitor-<session>``, where the session is a
random name that the browser made. A visitor whose browser sent none owns nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from agentic_reporting.workflows.tower.records import ORG, VISITOR, Case


@dataclass(frozen=True)
class Caller:
    """One caller: what they own, and whether they hold the role ``approver``."""

    owner: str = ""
    approver: bool = False

    @property
    def signed_in(self) -> bool:
        """True for a person with a checked token, false for a visitor."""
        return bool(self.owner) and not self.owner.startswith(VISITOR)

    def may_see(self, case: Case) -> bool:
        """Everybody sees the organisation's cases; a replay case is seen by its owner only."""
        return case.owner in (ORG, self.owner)

    def may_decide(self, case: Case) -> bool:
        """An approver decides a live case; a replay case needs an approver who also owns it."""
        return self.approver and self.may_see(case)
