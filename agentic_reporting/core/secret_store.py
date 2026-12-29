"""One secret setting, from the environment or from AWS Secrets Manager.

    client_secret = secret_store.read("DEMAND_CLIENT_SECRET")

``$DEMAND_CLIENT_SECRET`` holds the value itself (a laptop, the tests). ``$DEMAND_CLIENT_SECRET_ID``
holds only the name of the secret, and the value is read from Secrets Manager: then nobody who can
see the function's settings can see the secret, every read is logged by AWS, and there is one copy
to change. Terraform sets the second one (``infra/modules/app/secrets.tf``).
"""

from __future__ import annotations

import os


def is_set(name: str) -> bool:
    """True when the setting exists, by value or by secret name. Reads no secret."""
    return bool(os.environ.get(name, "").strip() or os.environ.get(f"{name}_ID", "").strip())


def read(name: str) -> str:
    """The secret's value. Not cached: the caller keeps what it builds from it."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    import boto3
    reply = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ[f"{name}_ID"].strip())
    return reply["SecretString"].strip()
