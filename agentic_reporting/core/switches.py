"""Switches that are asked before the code behind them is loaded.

    switches.long_investigations()      # LONG_INVESTIGATIONS == "1" (ADR-0049)
    switches.product_is_on()            # DEMO_ENABLED == "true"

A feature that is off must cost a cold start nothing, so its switch cannot live in the feature's own
package. Set by Terraform (``infra/modules/app/long_investigation.tf``).
"""

from __future__ import annotations

import os


def product_is_on() -> bool:
    """The owner's kill switch (``DEMO_ENABLED``): off, no route and no run asks a model."""
    return os.environ.get("DEMO_ENABLED", "false").lower() == "true"


def long_investigations() -> bool:
    return os.environ.get("LONG_INVESTIGATIONS", "").strip() == "1"
