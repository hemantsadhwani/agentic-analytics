"""The demand-planning agent's contract: every typed part that crosses the A2A boundary (ADR-0036).

Two agents, two owners. The sales assistant (``agentic_reporting``) asks; the demand-planning
agent (this package) owns forecasting and answers. They exchange **typed data parts only**.
Neither side puts the other's text into a model prompt, and neither trusts the other's numbers:

* the request carries a series and a month, never a figure. The agent reads its own store;
* the verdict carries the agent's own figures, each one computed by code from its own data;
* the note is the agent's short text for a person. The sales assistant shows it, labelled, and
  never feeds it to a model.

Everything here is plain Pydantic, with ``extra="forbid"``: an unknown field is an error, not a
surprise. On the wire the keys are camelCase (``to_wire`` / ``from_wire`` at the end of this
file); the models keep Python's names. ``agentic_reporting`` does not import this package
(``tests/demand_agent/test_demand_boundary.py``);
it keeps its own copy of these shapes and a contract test proves the two agree.

**The task, state by state** (A2A names; the spec's ``TASK_STATE_`` prefix is left out here):

    SUBMITTED        the request passed the rules and was stored; the worker has not started
    WORKING          the re-test is running (the status message says "model 3 of 8")
    INPUT_REQUIRED   the verdict is ready and waits for a demand planner's decision
    COMPLETED        a planner approved or declined; the verdict artifact carries the sign-off
    REJECTED         the agent refused the request (``Refusal``); nothing was computed
    FAILED           the worker failed twice; the status message says why, in plain words
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = 1
SKILL_ID = "review-forecast"
PLANNER_GROUP = "demand-planner"          # the Cognito group whose members may sign a review

# OAuth2 scopes on the agent's resource server. The token carries "<resource>/<scope>".
SCOPE_REQUEST = "review.request"          # open a review
SCOPE_READ = "review.read"                # read a review's state and verdict
SCOPE_SIGN = "review.sign"                # deliver a planner's decision
SCOPE_TOWER = "review.request.tower"      # open a review that the control tower asks for: no person
SCOPES: tuple[str, ...] = (SCOPE_REQUEST, SCOPE_READ, SCOPE_SIGN, SCOPE_TOWER)
TOWER = "system:tower"                    # who asked then. No user id holds a colon, so no person has it

# The second credential: the signed-in person's own access token, in this request header.
# The agent verifies it against the identity provider's keys; it is never stored or logged.
USER_TOKEN_HEADER = "X-User-Authorization"

PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
TRACE = r"^[A-Za-z0-9_-]{8,64}$"

Verdict = Literal["keep", "watch", "re_evaluate"]
Decision = Literal["approve", "decline"]
RefusalCode = Literal[
    "bad_request",        # the data part is missing or does not match ReviewRequest
    "unknown_series",     # the agent's store has no such series
    "too_short",          # the series has under MIN_HISTORY months: no model forecasts it
    "no_record",          # the store holds no one-month-ahead record for that month
    "inside_band",        # the agent's own record says the actual fell inside the band
    "daily_cap",          # today's reviews are used up
    "duplicate",          # this message, or this series and month, already has a review:
                          # ``review_id`` names it, and the caller reads that task instead
]


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())


class ReviewRequest(_Part):
    """Opens a review. A series and a month: no numbers, no free text."""
    kind: Literal["forecast_review_request"] = "forecast_review_request"
    version: Literal[1] = CONTRACT_VERSION
    series_id: str = Field(min_length=1, max_length=120)   # "total", "Bikes", "Bikes|Northwest"
    period: str = Field(pattern=PERIOD)                    # the month to review, YYYY-MM
    trace_id: str = Field(pattern=TRACE)                   # the caller's id, logged on both sides
    investigation_id: str | None = Field(default=None, max_length=64)   # a reference, nothing more


class Record(_Part):
    """What the agent's own store says about that month (one-month-ahead backtest forecast)."""
    forecast_p50: float
    p10: float
    p90: float
    actual: float
    band_level: int                    # 80: p10 to p90
    inside_band: bool
    error_pct: float                   # (forecast - actual) / actual, in percent; + is over-forecast


class ModelRow(_Part):
    """One model on this series: its error over every backtest origin, and on the month itself."""
    model_name: str
    is_champion: bool
    is_baseline: bool
    wape_pct: float                    # all origins, all steps, this series only
    bias_pct: float                    # same rows; + is over-forecast
    forecast: float                    # its one-month-ahead forecast for the month
    error_pct: float                   # that forecast against the actual, in percent


class Miss(_Part):
    abs_error_pct: float               # the champion's miss on the month
    typical_abs_error_pct: float       # its median one-month-ahead miss on the other months
    times_typical: float               # the first divided by the second
    closer_models: list[str]           # models whose miss on the month was under half the champion's


class Basis(_Part):
    """Which data and code the verdict stands on."""
    store_run_id: str
    trained_through: str
    data_hash: str
    git_commit: str
    origins: list[str]                 # the backtest cutoffs re-run, YYYY-MM
    models: list[str]


class SignOff(_Part):
    decision: Decision
    by: str                            # the planner's user id (the token's sub)
    comment: str = Field(default="", max_length=300)
    at: str                            # ISO time, UTC


class ReviewVerdict(_Part):
    """The artifact. Present from INPUT_REQUIRED on; ``sign_off`` is filled at COMPLETED."""
    # Since 17 Dec 2026 the agent completes a "keep" or "watch" review itself: such a task is
    # COMPLETED with ``sign_off`` empty. No field changed, so the version did not.
    kind: Literal["forecast_review"] = "forecast_review"
    version: Literal[1] = CONTRACT_VERSION
    review_id: str                     # the A2A task id
    series_id: str
    period: str = Field(pattern=PERIOD)
    record: Record
    champion: str
    best_other: str                    # the best model that is not the champion, by WAPE
    gain_pct: float                    # how much lower its WAPE is, relative; negative = worse
    models: list[ModelRow]             # the champion first, then by WAPE
    miss: Miss
    verdict: Verdict
    reasons: list[str]                 # written by code, each with its numbers
    note: str                          # up to 3 sentences for the planner
    note_source: Literal["model", "code"]
    basis: Basis
    model_calls: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    requested_by: str                  # the requester's user id (the token's sub), or TOWER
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
    review_id: str | None = None       # set with "duplicate": the review that already exists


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
