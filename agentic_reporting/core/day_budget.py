"""One day's budget: the public questions, and the dollars everybody spends on models.

One item per UTC day holds two counts:

* ``calls``: the public chat's questions, at most ``DAILY_CALL_CAP``;
* ``spent_usd``: model dollars of the public chat, the signed-in chat and the reports together,
  at most ``DAILY_USD_CAP``. This is the one cap on the bill.

The public chat asks ``admit()`` (one conditional write). The other two ask ``under_cap()`` (one
read) and count their questions or runs elsewhere (``chat_limits``, ``report_rows``). Everybody
adds the cost with ``spend()`` after the answer. So the cap can be passed only by what was already
running when it was reached.

Not in it: the demand agent, a separate deployment with its own cap on reviews a day.
"""

from __future__ import annotations

import hashlib
import os
import threading
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple


def today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _expires() -> int:
    """When DynamoDB may delete a day's item: 30 days from now."""
    return int((datetime.now(UTC) + timedelta(days=30)).timestamp())


def step_mark(step: str) -> str:
    """The name under which a day remembers that ``step`` was charged (also a legal counter name
    of the state store)."""
    return "s_" + hashlib.sha256(step.encode("utf-8")).hexdigest()[:20]


class DayBook(NamedTuple):
    """Where the dollars of a day are counted in the state store: an owner's counter of one kind."""
    owner: str
    kind: str


class MemoryBudget:
    """Local stand-in for the DynamoDB counter."""

    def __init__(self, call_cap: int, usd_cap: float) -> None:
        self.call_cap, self.usd_cap = call_cap, usd_cap
        self.days: dict[str, dict[str, float]] = {}
        self.lock = threading.Lock()

    def admit(self) -> bool:
        with self.lock:
            d = self.days.setdefault(today(), {"calls": 0, "spent_usd": 0.0})
            if d["calls"] >= self.call_cap or d["spent_usd"] >= self.usd_cap:
                return False
            d["calls"] += 1
            return True

    def add_calls(self, n: int) -> None:
        """Model calls past the one ``admit`` counted (an investigation makes several)."""
        with self.lock:
            self.days.setdefault(today(), {"calls": 0, "spent_usd": 0.0})["calls"] += n

    def under_cap(self) -> bool:
        """True while today's dollars, from every route together, are under the cap."""
        return self.status()["spent_usd"] < self.usd_cap

    def spend(self, usd: float) -> None:
        with self.lock:
            self.days.setdefault(today(), {"calls": 0, "spent_usd": 0.0})["spent_usd"] += usd

    def spend_once(self, step: str, usd: float, day: str) -> bool:
        """``spend`` for one step of a job, on the step's own ``day``: a repeat adds nothing."""
        with self.lock:
            d = self.days.setdefault(day, {"calls": 0, "spent_usd": 0.0})
            if step_mark(step) in d:
                return False
            d[step_mark(step)] = 1
            d["spent_usd"] += usd
            return True

    def status(self) -> dict[str, Any]:
        d = self.days.get(today(), {"calls": 0, "spent_usd": 0.0})
        return {"day": today(), "calls": int(d["calls"]), "spent_usd": round(d["spent_usd"], 6),
                "call_cap": self.call_cap, "usd_cap": self.usd_cap}


class DynamoBudget:
    """One item per UTC day: ``{day, calls, spent_usd, expires}``; expired by TTL after 30 days."""

    def __init__(self, table: str, call_cap: int, usd_cap: float, client: Any = None,
                 key_prefix: str = "") -> None:
        self.table, self.call_cap, self.usd_cap = table, call_cap, usd_cap
        self._client = client
        self.key_prefix = key_prefix      # "investigate#": a second counter in the same table

    def _key(self) -> dict[str, Any]:
        return {"day": {"S": self.key_prefix + today()}}

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("dynamodb")
        return self._client

    def admit(self) -> bool:
        try:
            self.client.update_item(
                TableName=self.table, Key=self._key(),
                UpdateExpression="ADD calls :one SET expires = :exp",
                ConditionExpression="(attribute_not_exists(calls) OR calls < :cap) AND "
                                    "(attribute_not_exists(spent_usd) OR spent_usd < :usd)",
                ExpressionAttributeValues={":one": {"N": "1"}, ":cap": {"N": str(self.call_cap)},
                                           ":usd": {"N": str(self.usd_cap)},
                                           ":exp": {"N": str(_expires())}})
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def under_cap(self) -> bool:
        """True while today's dollars, from every route together, are under the cap."""
        return self.status()["spent_usd"] < self.usd_cap

    def spend(self, usd: float) -> None:
        if usd > 0:
            self.client.update_item(
                TableName=self.table, Key=self._key(),
                UpdateExpression="ADD spent_usd :c SET expires = :exp",
                ExpressionAttributeValues={":c": {"N": f"{usd:.8f}"}, ":exp": {"N": str(_expires())}})

    def spend_once(self, step: str, usd: float, day: str) -> bool:
        """``spend`` for one step of a job, on the step's own ``day``: a repeat adds nothing. The
        step's mark and its dollars are one write, so no crash can leave one without the other."""
        try:
            self.client.update_item(
                TableName=self.table, Key={"day": {"S": self.key_prefix + day}},
                UpdateExpression="ADD spent_usd :c, #step :one SET expires = :exp",
                ConditionExpression="attribute_not_exists(#step)",
                ExpressionAttributeNames={"#step": step_mark(step)},
                ExpressionAttributeValues={":c": {"N": f"{usd:.8f}"}, ":one": {"N": "1"},
                                           ":exp": {"N": str(_expires())}})
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def add_calls(self, n: int) -> None:
        """Model calls past the one ``admit`` counted (an investigation makes several)."""
        if n > 0:
            self.client.update_item(
                TableName=self.table, Key=self._key(), UpdateExpression="ADD calls :n",
                ExpressionAttributeValues={":n": {"N": str(int(n))}})

    def status(self) -> dict[str, Any]:
        item = self.client.get_item(TableName=self.table, Key=self._key(),
                                    ConsistentRead=True).get("Item", {})
        return {"day": today(), "calls": int(item.get("calls", {}).get("N", 0)),
                "spent_usd": round(float(item.get("spent_usd", {}).get("N", 0)), 6),
                "call_cap": self.call_cap, "usd_cap": self.usd_cap}


def budget_from_env() -> Any:
    """Today's budget with the caps of this environment: DynamoDB when ``BUDGET_TABLE`` is set."""
    table = os.environ.get("BUDGET_TABLE")
    calls = int(os.environ.get("DAILY_CALL_CAP", "300"))
    usd = float(os.environ.get("DAILY_USD_CAP", "1.0"))
    return DynamoBudget(table, calls, usd) if table else MemoryBudget(calls, usd)
