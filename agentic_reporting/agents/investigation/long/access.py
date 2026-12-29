"""Who may read the data NOW. A job outlives the token that started it, so no step trusts a token.

    groups = directory.groups(person)          # asks the sign-in service; None: no longer a user
    may_read(readers, groups)

``readers`` is a list of group names, as on a document (``doc_search``): ``"all"`` means everybody
signed in. Something built from several sources may be read only by who may read every one of them
(``narrowest``); when no single group may, nobody may. That can hide too much, never too little.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from agentic_reporting.data.doc_search import EVERYONE, NOBODY

KEPT_SECONDS = 30              # how long somebody may still LOOK after a right was taken away
KEPT_PEOPLE = 1_000            # in one worker, so its memory stays small


@dataclass(frozen=True)
class Person:
    """Whom to look up: the sign-in service finds a person by ``username``, and ``user_id`` (the
    token's ``sub``) proves it is still the same person."""
    user_id: str
    username: str


class Directory(Protocol):
    def groups(self, person: Person) -> frozenset[str] | None: ...


class CognitoDirectory:
    """The user pool itself. It keeps nothing: the next step asks again."""

    def __init__(self, pool_id: str, client: Any = None) -> None:
        self.pool_id, self._client = pool_id, client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("cognito-idp")
        return self._client

    def groups(self, person: Person) -> frozenset[str] | None:
        """The person's groups now. None: deleted, switched off, or the name belongs to somebody else
        now. Any other failure is raised: a step that cannot check does not go on."""
        who = {"UserPoolId": self.pool_id, "Username": person.username}
        try:
            user = self.client.admin_get_user(**who)
        except self.client.exceptions.UserNotFoundException:
            return None
        sub = next((a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub"), "")
        if not user.get("Enabled") or sub != person.user_id:
            return None
        names: set[str] = set()
        more: dict[str, str] = {}
        while True:
            page = self.client.admin_list_groups_for_user(**who, **more)
            names |= {group["GroupName"] for group in page["Groups"]}
            if not page.get("NextToken"):
                return frozenset(names)
            more = {"NextToken": page["NextToken"]}


class Recent:
    """What the sign-in service said, kept for ``KEPT_SECONDS``: a page that is open asks every few
    seconds, and each question is two calls to a service with a small shared limit. For looking only:
    who starts, stops or decides is asked about anew (``now``), and so is every step of a job."""

    def __init__(self, directory: Directory, clock: Callable[[], float] = time.time) -> None:
        self.directory, self.clock = directory, clock
        self._kept: dict[Person, tuple[float, frozenset[str] | None]] = {}

    def groups(self, person: Person) -> frozenset[str] | None:
        at, groups = self._kept.get(person, (0.0, None))
        return groups if self.clock() < at + KEPT_SECONDS else self.now(person)

    def now(self, person: Person) -> frozenset[str] | None:
        groups = self.directory.groups(person)
        if len(self._kept) >= KEPT_PEOPLE:
            self._kept.clear()
        self._kept[person] = (self.clock(), groups)
        return groups


class StaticDirectory:
    """User id -> groups, in this process: for tests and a laptop."""

    def __init__(self, people: dict[str, Iterable[str]]) -> None:
        self.people = {user_id: frozenset(groups) for user_id, groups in people.items()}

    def groups(self, person: Person) -> frozenset[str] | None:
        return self.people.get(person.user_id)


def may_read(readers: Iterable[str], groups: Iterable[str] | None) -> bool:
    """True when somebody in ``groups`` may read something open to ``readers``. ``groups`` None (no
    longer a user): never, not even what is open to all."""
    if groups is None:
        return False
    allowed = set(readers)
    return EVERYONE in allowed or bool(allowed & (set(groups) - {NOBODY}))


def narrowest(*sources: Iterable[str]) -> list[str]:
    """The readers of something built from all ``sources``."""
    left: set[str] | None = None
    for readers in sources:
        names = set(readers)
        if EVERYONE in names:
            continue
        left = names if left is None else left & names
    if left is None:
        return [EVERYONE]
    return sorted(left) or [NOBODY]
