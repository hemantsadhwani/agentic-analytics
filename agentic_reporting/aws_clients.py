"""One place that makes the Bedrock clients, with limits on how long a call may hang.

The AWS library waits 60 seconds for an answer and tries three times. The function behind
``/api`` lives 29 seconds, so one call that hangs would use up the whole answer and the visitor
would get an error from AWS instead of ours. Two settings, from the environment:

* ``MODEL_READ_TIMEOUT_S``: seconds one try may wait for the model (unset: 60);
* ``MODEL_ATTEMPTS``: tries in all, the first one included (unset: 3).

Terraform sets them per function (``api.tf``, ``agui.tf``, ``web.tf``): short where a person waits.
They limit one call. They are not a limit on a whole answer, which may make several calls.
"""

from __future__ import annotations

import os
from typing import Any

CONNECT_SECONDS = 3
READ_SECONDS = 60.0
ATTEMPTS = 3


def bedrock_runtime(region: str | None = None, *, read_seconds: float | None = None,
                    attempts: int | None = None) -> Any:
    """A ``bedrock-runtime`` client. ``read_seconds`` and ``attempts`` win over the environment."""
    import boto3
    from botocore.config import Config
    if read_seconds is None:
        read_seconds = float(os.environ.get("MODEL_READ_TIMEOUT_S") or READ_SECONDS)
    if attempts is None:
        attempts = int(os.environ.get("MODEL_ATTEMPTS") or ATTEMPTS)
    limits = Config(connect_timeout=CONNECT_SECONDS, read_timeout=read_seconds,
                    retries={"mode": "standard", "total_max_attempts": attempts})
    return boto3.client("bedrock-runtime", region_name=region, config=limits)
