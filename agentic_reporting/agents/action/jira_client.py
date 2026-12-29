"""The plain HTTP side of Jira Cloud (REST API v3): sign-in, time limits, a few careful retries.

    jira = JiraClient(account_from_env())
    jira.get("/rest/api/3/project/SCT")
    jira.post("/rest/api/3/issue", {...})

The account is one JSON object in AWS Secrets Manager (``docs/runbooks/tickets_and_jira.md``). Nothing
here logs, and no error message holds the address, the e-mail or the token.

A question is asked again after any failure. An order (``post``) is sent again only when Jira certainly
did not take it: no connection, or "too many requests". When the answer never came, nobody knows, and the
error is ``TicketsUnavailable``; when it is certain that nothing happened, it is ``NothingOpened``.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2  # the MCP package's own HTTP library: in every image that has it

from agentic_reporting.agents.action.tickets_contract import NothingOpened, TicketsUnavailable
from agentic_reporting.core import secret_store

SECRET = "JIRA_SECRET"                  # the setting JIRA_SECRET_ID holds the secret's name
TIMEOUT = httpx2.Timeout(8.0, connect=3.0)
TRIES = 3
PAUSE_SECONDS = 0.5
SITE = re.compile(r"https://[a-z0-9-]+\.atlassian\.net")
PROJECT = re.compile(r"[A-Z][A-Z0-9_]{1,9}")

DOWN = "Jira does not answer. The case still waits, and no second ticket will be opened. Try again later."
NOT_REACHED = "Jira is not working just now. No ticket was opened, and the case still waits. Try again later."
REFUSED_SIGN_IN = "Jira refused the sign-in. No ticket was opened. The Jira token must be checked."
BAD_SECRET = "The Jira secret is not the JSON object that the runbook describes."


@dataclass(frozen=True)
class JiraAccount:
    """Where Jira is and who signs in. The e-mail and the token never show in a repr."""
    site: str
    project: str
    email: str = field(repr=False)
    token: str = field(repr=False)


def is_on() -> bool:
    """True when the Jira secret is configured. Reads no secret."""
    return secret_store.is_set(SECRET)


def account_from_env() -> JiraAccount:
    """The account in the Jira secret; ``ValueError`` in plain words when it is not usable."""
    try:
        parts = json.loads(secret_store.read(SECRET))
        account = JiraAccount(site=parts["site"].rstrip("/"), project=parts["project"],
                              email=parts["email"], token=parts["token"])
        good = SITE.fullmatch(account.site) and PROJECT.fullmatch(account.project)
    except (ValueError, KeyError, TypeError, AttributeError):
        good = None
    if not good:
        raise ValueError(BAD_SECRET)    # outside the except: its error would quote the secret
    return account


class JiraClient:
    """Signed requests to one Jira site. It never follows a redirect."""

    def __init__(self, account: JiraAccount, http: httpx2.Client | None = None,
                 pause: Callable[[float], None] = time.sleep) -> None:
        self.account, self.pause = account, pause
        self.http = http or httpx2.Client(timeout=TIMEOUT)
        self._sign_in = httpx2.BasicAuth(account.email, account.token)

    def get(self, path: str, **params: str) -> dict[str, Any]:
        """Ask Jira. ``LookupError`` when there is no such thing."""
        return self._answer("GET", path, params=params)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """Give Jira an order, once."""
        return self._answer("POST", path, json=body)

    def _answer(self, method: str, path: str, **content: Any) -> dict[str, Any]:
        for attempt in range(1, TRIES + 1):
            reply = self._send(method, path, last=attempt == TRIES, **content)
            if reply is not None:
                return _body(reply, asked=method == "GET")
            self.pause(PAUSE_SECONDS * attempt)
        raise AssertionError("the last try returns or raises")

    def _send(self, method: str, path: str, *, last: bool, **content: Any) -> httpx2.Response | None:
        """One try. None: it is safe to try again, and there is a try left."""
        try:
            reply = self.http.request(method, f"{self.account.site}{path}", auth=self._sign_in, **content)
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            if last:
                raise NothingOpened(NOT_REACHED) from None
            return None
        except httpx2.HTTPError:
            if method != "GET":
                raise TicketsUnavailable(DOWN) from None
            if last:
                raise NothingOpened(NOT_REACHED) from None
            return None
        again = reply.status_code == 429 or (method == "GET" and reply.status_code >= 500)
        return None if again and not last else reply


def _body(reply: httpx2.Response, *, asked: bool) -> dict[str, Any]:
    """The reply's JSON, or the refusal in plain words."""
    status = reply.status_code
    if status in (401, 403):
        raise NothingOpened(REFUSED_SIGN_IN)
    if status == 404 and asked:
        raise LookupError("Jira has no such thing")
    if status >= 500:
        raise NothingOpened(NOT_REACHED) if asked else TicketsUnavailable(DOWN)
    if status >= 300:
        raise NothingOpened(f"Jira refused the request (HTTP {status}{_fields(reply)}). "
                            "No ticket was opened.")
    try:
        return dict(reply.json())
    except (ValueError, TypeError):
        raise TicketsUnavailable(DOWN) from None


def _fields(reply: httpx2.Response) -> str:
    """The names of the fields Jira did not like, never their values."""
    try:
        names = sorted(reply.json()["errors"])
    except (ValueError, KeyError, TypeError):
        return ""
    return f", fields: {', '.join(names)}" if names else ""
