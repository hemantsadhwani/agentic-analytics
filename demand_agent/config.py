"""The front door's settings, read once from the environment, and the guard for local-only code.

    settings = Settings.from_env()      # raises if any sign-in setting is missing

Every value is set by Terraform (``infra/modules/app/demand.tf``). There is no switch that
turns sign-in off: if the issuer or a client id is missing, the front door refuses to start
rather than run open. Local and conformance runs build their own ``Settings`` in code, and
both refuse to run inside a Lambda function (``refuse_in_lambda``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DAILY_CAP = 40
REQUIRED = ("DEMAND_TABLE", "DEMAND_WORKER_FUNCTION", "AUTH_ISSUER", "AUTH_CLIENT_ID",
            "DEMAND_AGENT_CLIENT_ID", "DEMAND_RESOURCE", "DEMAND_TOKEN_URL")


def in_lambda() -> bool:
    """True inside AWS Lambda: Lambda always sets this variable, a laptop never does."""
    return bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


def refuse_in_lambda(what: str) -> None:
    """Stop local-only code (dev keys, conformance mode) from ever running in the cloud."""
    if in_lambda():
        raise RuntimeError(f"{what} is for a laptop only and refuses to run in AWS Lambda")


@dataclass(frozen=True)
class Settings:
    table: str                 # the task table (DynamoDB)
    worker_function: str       # the worker Lambda the front door starts
    issuer: str                # the user pool: both kinds of token come from it
    user_client_id: str        # the web app client: a signed-in person's token
    agent_client_id: str       # the machine client: the calling agent's token
    resource: str              # the resource server; a scope reads "<resource>/review.request"
    token_url: str             # where a caller gets an agent token (shown on the card)
    daily_cap: int = DEFAULT_DAILY_CAP

    @classmethod
    def from_env(cls, *, own_worker: bool = False) -> Settings:
        """``own_worker``: the reviews run in this same process, so there is no worker function."""
        required = [k for k in REQUIRED if not (own_worker and k == "DEMAND_WORKER_FUNCTION")]
        missing = [k for k in required if not os.environ.get(k, "").strip()]
        if missing:
            # No fallback to "open": a front door without sign-in settings must not start.
            raise RuntimeError(f"the demand agent needs {', '.join(missing)}; it will not run "
                               "without sign-in")
        cap = int(os.environ.get("DEMAND_DAILY_CAP") or DEFAULT_DAILY_CAP)
        if cap < 0:
            raise RuntimeError("DEMAND_DAILY_CAP must be 0 or more")
        e = os.environ
        return cls(table=e["DEMAND_TABLE"], worker_function=e.get("DEMAND_WORKER_FUNCTION", ""),
                   issuer=e["AUTH_ISSUER"].rstrip("/"), user_client_id=e["AUTH_CLIENT_ID"],
                   agent_client_id=e["DEMAND_AGENT_CLIENT_ID"], resource=e["DEMAND_RESOURCE"],
                   token_url=e["DEMAND_TOKEN_URL"], daily_cap=cap)

    def scope(self, name: str) -> str:
        """The scope as Cognito writes it into a token: ``<resource>/<name>``."""
        return f"{self.resource}/{name}"
