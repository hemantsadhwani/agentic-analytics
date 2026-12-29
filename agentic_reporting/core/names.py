"""A friendly name for someone who signed in with Google, and never their e-mail (ADR-0028).

The access token of a Google user says only ``username = "google_<a long number>"``. The page
shows names to other people ("Started by" in the reports table), so we want a first name,
and we must never show one person's e-mail address to another.

How we get the first name, once per person:

    chat Lambda --GET /oauth2/userInfo, Authorization: Bearer <the same access token>--> Cognito
                <-- {"given_name": "Priya", "email": ..., ...}

* Cognito checks the token itself, so a forged token gets nothing. We never read an ID token
  the browser sends: the browser could have made it up.
* We keep only ``given_name`` (cleaned), in the state store under the person's own owner
  (``u:<sub>``), for 30 days. The e-mail in the answer is dropped at once: never stored,
  never logged.
* No first name, or the lookup failed: the name is "Google user". A failed lookup is not
  saved, so the next request tries again.

Why ``userInfo`` and not ``cognito-idp:AdminGetUser``: it needs no IAM right at all. The
permissions boundary every role wears (``infra/bootstrap/boundary.json.tftpl``) has no
``cognito-idp`` action, so ``AdminGetUser`` would be denied anyway.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from agentic_reporting.core.identity import GOOGLE_NAME, User, owner_of
from agentic_reporting.core.store.base import PutOptions

KIND, KEY = "profile", "display_name"     # where the cached first name is kept
KEEP_DAYS = 30                            # then ask Cognito again (the person may rename)
MAX_NAME = 40
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

UserInfo = Callable[[str], dict[str, Any]]   # access token -> Cognito's userInfo answer


def clean_first_name(value: object) -> str | None:
    """A safe first name, or None. Anything with "@" is refused: it may be an e-mail."""
    if not isinstance(value, str):
        return None
    name = " ".join(_CONTROL.sub(" ", value).split())[:MAX_NAME].strip()
    return name if name and "@" not in name else None


def bearer_token(event: dict[str, Any]) -> str | None:
    """The access token API Gateway already checked: the ``Authorization`` header."""
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    value = headers.get("authorization")
    if not isinstance(value, str) or not value.strip():
        return None
    token = value.strip()
    return token[7:].strip() if token[:7].lower() == "bearer " else token


def known_first_name(owner: str, store: Any) -> str | None:
    """The first name kept for ``owner``, or None. It asks nobody: for a name shown to other people."""
    cached = store.get(owner, KIND, KEY)
    return cached["name"] if cached and isinstance(cached.get("name"), str) else None


def with_first_name(user: User, store: Any, token: str | None, userinfo: UserInfo | None,
                    *, now: float) -> User:
    """``user`` with ``name`` = their cached or fetched first name, else "Google user"."""
    owner = owner_of(user)
    if known := known_first_name(owner, store):
        return replace(user, name=known)
    if userinfo is None or not token:
        return replace(user, name=GOOGLE_NAME)
    try:
        info = userinfo(token)
    except Exception:  # noqa: BLE001  a lookup that fails must never stop the request
        return replace(user, name=GOOGLE_NAME)
    name = clean_first_name(info.get("given_name") if isinstance(info, dict) else None) or GOOGLE_NAME
    store.put(owner, KIND, KEY, {"name": name}, PutOptions(expires_at=int(now + KEEP_DAYS * 86400)))
    return replace(user, name=name)


def userinfo_from_env() -> UserInfo | None:
    """Cognito's userInfo endpoint from ``AUTH_USERINFO_URL`` (set by Terraform only when
    Google sign-in is on). None when it is not set."""
    url = os.environ.get("AUTH_USERINFO_URL", "")
    if not url.startswith("https://"):
        return None

    def fetch(token: str) -> dict[str, Any]:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=3) as r:  # noqa: S310  https only, see above
            return json.loads(r.read().decode("utf-8"))
    return fetch
