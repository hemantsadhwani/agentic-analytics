"""The sales assistant's own copy of the demand-planning agent's contract (ADR-0036).

Two agents, two owners, two packages. The sales assistant never imports ``demand_agent``
(``tests/demand_agent/test_demand_boundary.py``), so it keeps its own copy of the four typed parts that
cross the A2A boundary: ``ReviewRequest`` (we send it), ``PlannerDecision`` (we send it),
``ReviewVerdict`` and ``Refusal`` (we read them). ``tests/demand_agent/test_demand_review_contract.py``
imports both copies and fails if any pair's JSON schema differs, so a change on one side
cannot slip through unseen.

Every model forbids unknown fields. A part from the agent that does not validate is "something
we do not understand": the page says so and shows nothing from it. Class names, field names,
types and docstrings are copied exactly, because they are all part of the schema.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = 1
SKILL_ID = "review-forecast"
PLANNER_GROUP = "demand-planner"          # the Cognito group whose members may sign a review

# OAuth2 scopes on the agent's resource server. One token per scope, the narrowest per call.
SCOPE_REQUEST = "review.request"          # open a review
SCOPE_READ = "review.read"                # read a review's state and verdict
SCOPE_SIGN = "review.sign"                # deliver a planner's decision
SCOPE_TOWER = "review.request.tower"      # open a review that the control tower asks for: no person

# The second credential: the signed-in person's own access token, in this request header.
USER_TOKEN_HEADER = "X-User-Authorization"

PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
TRACE = r"^[A-Za-z0-9_-]{8,64}$"

Verdict = Literal["keep", "watch", "re_evaluate"]
Decision = Literal["approve", "decline"]
RefusalCode = Literal[
    "bad_request",
    "unknown_series",
    "too_short",
    "no_record",
    "inside_band",
    "daily_cap",
    "duplicate",
]


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())


class ReviewRequest(_Part):
    """Opens a review. A series and a month: no numbers, no free text."""
    kind: Literal["forecast_review_request"] = "forecast_review_request"
    version: Literal[1] = CONTRACT_VERSION
    series_id: str = Field(min_length=1, max_length=120)
    period: str = Field(pattern=PERIOD)
    trace_id: str = Field(pattern=TRACE)
    investigation_id: str | None = Field(default=None, max_length=64)


class Record(_Part):
    """What the agent's own store says about that month (one-month-ahead backtest forecast)."""
    forecast_p50: float
    p10: float
    p90: float
    actual: float
    band_level: int
    inside_band: bool
    error_pct: float


class ModelRow(_Part):
    """One model on this series: its error over every backtest origin, and on the month itself."""
    model_name: str
    is_champion: bool
    is_baseline: bool
    wape_pct: float
    bias_pct: float
    forecast: float
    error_pct: float


class Miss(_Part):
    abs_error_pct: float
    typical_abs_error_pct: float
    times_typical: float
    closer_models: list[str]


class Basis(_Part):
    """Which data and code the verdict stands on."""
    store_run_id: str
    trained_through: str
    data_hash: str
    git_commit: str
    origins: list[str]
    models: list[str]


class SignOff(_Part):
    decision: Decision
    by: str
    comment: str = Field(default="", max_length=300)
    at: str


class ReviewVerdict(_Part):
    """The artifact. Present from INPUT_REQUIRED on; ``sign_off`` is filled at COMPLETED."""
    kind: Literal["forecast_review"] = "forecast_review"
    version: Literal[1] = CONTRACT_VERSION
    review_id: str
    series_id: str
    period: str = Field(pattern=PERIOD)
    record: Record
    champion: str
    best_other: str
    gain_pct: float
    models: list[ModelRow]
    miss: Miss
    verdict: Verdict
    reasons: list[str]
    note: str
    note_source: Literal["model", "code"]
    basis: Basis
    model_calls: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    requested_by: str
    sign_off: SignOff | None = None


class PlannerDecision(_Part):
    """Continues a review that waits at INPUT_REQUIRED. The signer comes from the verified
    user token, never from this part."""
    kind: Literal["planner_decision"] = "planner_decision"
    version: Literal[1] = CONTRACT_VERSION
    decision: Decision
    comment: str = Field(default="", max_length=300)


class Refusal(_Part):
    """Sent with REJECTED. ``message`` is written by code."""
    kind: Literal["forecast_review_refusal"] = "forecast_review_refusal"
    version: Literal[1] = CONTRACT_VERSION
    code: RefusalCode
    message: str
    review_id: str | None = None


# --- the wire's key names ---------------------------------------------------------------------
# In Python the fields are snake_case. On the wire every key is camelCase, like the rest of
# A2A's JSON (specification 5.5, and the conformance kit checks it on every reply): seriesId,
# forecastP50, signOff. The two functions below are the only place the names are converted.
# Values are never touched: a verdict is still "re_evaluate", a refusal still "inside_band".

_TO_CAMEL = re.compile(r"_([a-z0-9])")
_TO_SNAKE = re.compile(r"(?<=[a-z0-9])([A-Z])")


def to_wire(value: Any) -> Any:
    """A dumped part (``model_dump(mode="json")``) with the wire's key names."""
    if isinstance(value, dict):
        return {_TO_CAMEL.sub(lambda m: m.group(1).upper(), k): to_wire(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_wire(v) for v in value]
    return value


def from_wire(value: Any) -> Any:
    """A part as it arrived, with the models' field names. Raises ``ValueError`` if two keys
    name the same field (``seriesId`` and ``series_id`` together): one field, one value."""
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            name = _TO_SNAKE.sub(lambda m: "_" + m.group(1).lower(), k) if isinstance(k, str) else k
            if name in out:
                raise ValueError(f"the part names the field {name} twice")
            out[name] = from_wire(v)
        return out
    if isinstance(value, list):
        return [from_wire(v) for v in value]
    return value
