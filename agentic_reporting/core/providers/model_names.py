"""The name a visitor sees for a model.

    shown_name("bedrock-converse/arn:aws:bedrock:us-east-1:...:custom-model-deployment/abc")
    # "Amazon Nova Micro (fine-tuned)"

A fine-tuned model on Bedrock is called by its deployment's AWS address, which holds the account
id and says nothing to a reader. Every other model id is already a name and comes back unchanged.
The private records (audit lines, CloudWatch spans) keep the exact address.
"""

from __future__ import annotations

import os
import re
from typing import Any

from agentic_reporting.core.providers.pricing import CUSTOM_DEPLOYMENT_BASE

BASE_NAMES = {"amazon.nova-micro-v1:0": "Amazon Nova Micro"}
_DEPLOYMENT = re.compile(r"(?:bedrock-converse/)?arn:aws:bedrock:[^\s/]+:custom-model-deployment/\w+")


def shown_name(text: str | None) -> str | None:
    """``text`` with any custom deployment's address replaced by its base model's name."""
    if text is None:
        return None
    base = os.environ.get("READER_BASE_MODEL") or CUSTOM_DEPLOYMENT_BASE
    return _DEPLOYMENT.sub(f"{BASE_NAMES.get(base, base)} (fine-tuned)", text)


def public_reading(reading: dict[str, Any] | None) -> dict[str, Any] | None:
    """The question reader's record as the public API shows it: its name, no AWS address."""
    if reading is None:
        return None
    return {**reading, "model": shown_name(reading.get("model")),
            "error": shown_name(reading.get("error"))}
