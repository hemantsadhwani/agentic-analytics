"""Who is asking: one small ``User`` record, and the owner name that partitions stored state.

Every piece of stored state has an owner (ADR-0019). The owner is a plain string:

* ``"u:<user_id>"`` for one user's records (chat history, saved questions, rate limits);
* ``"org"`` for records the whole organisation shares (report runs, the report audit).

A user id may not contain ``:``, so no user id can produce the owner ``"org"`` or pretend to
be another user's owner. The stores (``agentic_reporting.core.store``) take the owner as their
first argument and never read across owners.

On the command line the identity is *claimed, not verified* (see ``local_user``). On the web
it comes from a verified sign-in token (``user_from_claims``, ADR-0025).
"""

from __future__ import annotations

import getpass
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

ROLES = frozenset({"approver"})     # "approver" may publish a report at the gate
ORG = "org"                         # owner of records shared by the whole organisation
# Cognito names a Google user "Google_<Google's id>", lower-cased in our case-insensitive pool
# (ADR-0028). It is a number, not a name, so the page never shows it.
GOOGLE_PREFIX = "google_"
GOOGLE_NAME = "Google user"         # shown until we know the person's first name

# No '#', '/', ':' or spaces: they are key separators in the stores.
_USER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,127}")
_NOT_ALLOWED = re.compile(r"[^A-Za-z0-9._@+-]")


def valid_user_id(s: object) -> bool:
    """True if ``s`` is a usable user id: 1 to 128 safe characters, starting with a letter or digit."""
    return isinstance(s, str) and _USER_ID.fullmatch(s) is not None


@dataclass(frozen=True)
class User:
    """One person. In the cloud ``user_id`` will be the sign-in service's subject id."""

    user_id: str
    roles: frozenset[str] = field(default_factory=frozenset)
    name: str = ""
    # Every group in the token, known role or not. They decide which documents this person may
    # read (specs/documents.yaml, ``folders``); they never give a role.
    groups: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not valid_user_id(self.user_id):
            raise ValueError(f"bad user id: {self.user_id!r}")
        roles = frozenset(self.roles)       # accept a set or a list; store a frozenset
        unknown = roles - ROLES
        if unknown:
            raise ValueError(f"unknown role(s): {sorted(unknown)}; known: {sorted(ROLES)}")
        object.__setattr__(self, "roles", roles)    # frozen dataclass: set once, here
        object.__setattr__(self, "groups", frozenset(self.groups))

    def has_role(self, role: str) -> bool:
        return role in self.roles


def owner_of(user: User) -> str:
    """The owner string for this user's own records: ``"u:<user_id>"``. Never equals ``ORG``."""
    return f"u:{user.user_id}"


class NotSignedIn(ValueError):
    """The request carries no usable signed-in identity. The web API answers HTTP 401."""


def groups_from_claim(value: object) -> list[str]:
    """The group names in a ``cognito:groups`` claim, in whatever shape it arrived.

    In the token it is a JSON list. API Gateway's JWT authorizer passes claims to Lambda as
    strings, and a list arrives as ``"[approver analyst]"`` (brackets, spaces). We also
    accept a real list, a JSON list in a string, and commas. Anything else gives no groups,
    so a garbled claim can only take roles away, never add them.
    """
    if isinstance(value, list | tuple):
        return [v for v in value if isinstance(v, str)]
    if not isinstance(value, str):
        return []
    text = value.strip()
    if text.startswith("[") and text.endswith("]"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [v for v in parsed if isinstance(v, str)]
        except ValueError:
            pass
        text = text[1:-1]
    return [p for p in re.split(r"[\s,]+", text) if p]


def user_from_claims(claims: object) -> User:
    """The ``User`` for a request, built ONLY from the verified token's claims.

    API Gateway has already checked the token's signature, issuer, audience and expiry
    before Lambda runs. ``user_id`` is the ``sub`` claim: Cognito's id for the person, never
    reused, never typed by them. Roles are the ``cognito:groups`` that are known roles
    (``ROLES``); any other group gives no role, only its documents (``User.groups``). ``name`` is
    the ``username`` claim, for display. A Google user gets ``GOOGLE_NAME`` instead;
    ``names.with_first_name`` may improve it. Signing in with Google gives no role: roles come
    only from groups an admin set.

    Only an access token is accepted (``token_use == "access"``): an ID token has the same
    issuer and audience, so the gateway alone cannot tell them apart.
    """
    if not isinstance(claims, dict):
        raise NotSignedIn("no token claims")
    if claims.get("token_use") != "access":
        raise NotSignedIn("send the access token, not the ID token")
    sub = claims.get("sub")
    if not valid_user_id(sub):
        raise NotSignedIn("the token has no usable subject (sub)")
    groups = frozenset(groups_from_claim(claims.get("cognito:groups")))
    name = claims.get("username")
    name = GOOGLE_NAME if is_google(claims) else name if isinstance(name, str) else ""
    return User(user_id=sub, roles=groups & ROLES, name=name, groups=groups)


def is_google(claims: object) -> bool:
    """True if these verified claims belong to someone who signed in with Google."""
    name = claims.get("username") if isinstance(claims, dict) else None
    return isinstance(name, str) and name.lower().startswith(GOOGLE_PREFIX)


def _clean_login(name: str) -> str:
    """Turn an operating-system login name into a valid user id (lowercase, unsafe chars -> '-')."""
    s = _NOT_ALLOWED.sub("-", name.strip().lower())
    s = s.lstrip("._@+-")[:128]           # must start with a letter or digit
    return s or "local"


def _parse_roles(text: str | Iterable[str] | None) -> frozenset[str]:
    if text is None:
        return frozenset()
    parts = text.split(",") if isinstance(text, str) else list(text)
    return frozenset(p.strip() for p in parts if p.strip())


def local_user(user: str | None = None, roles: str | None = None) -> User:
    """The user for a command-line run.

    The id comes from the argument, else ``$REPORT_USER``, else the operating-system login
    name. Roles come from the argument, else ``$REPORT_ROLES`` (comma separated), else none.

    This identity is **claimed, not verified**: anyone at the keyboard can type any name and
    any role. That is acceptable for a tool run on one's own laptop. The web API builds the
    same ``User`` from a verified token instead (``user_from_claims``), so code below this
    line does not change. There are no seeded accounts.
    """
    if user is None:
        user = os.environ.get("REPORT_USER") or None
    if user is None:
        try:
            login = getpass.getuser()
        except (OSError, KeyError):        # no login name available (some containers)
            login = "local"
        user = _clean_login(login)
    if roles is None:
        roles = os.environ.get("REPORT_ROLES")
    return User(user_id=user, roles=_parse_roles(roles))
