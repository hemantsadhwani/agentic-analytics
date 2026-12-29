"""``DynamoStore``: the state interface over one DynamoDB table. State in the cloud.

The key design (ADR-0020):

* partition key ``pk`` = the owner (``org`` or ``u:<user id>``). One owner, one partition:
  a ``query`` can only ever read one owner's items, by the shape of the table.
* sort key ``sk`` = ``"<kind>#<key>"``. Kinds and keys never hold ``#``, so the split is
  safe, and ``begins_with(sk, "<kind>#")`` reads one kind, ordered by key.
* ``body`` = the document as **one JSON string**. The low-level API has no float type (the
  resource API turns numbers into ``Decimal``), and nested maps of numbers come back as
  ``Decimal`` too. One string round-trips floats, nested lists and unicode exactly. We never
  filter on fields inside a body, so nothing is lost.
* counters (``add``) are numeric attributes ``c_<name>``, so DynamoDB itself can ``ADD`` to
  them and check the limits in one conditional write.
* ``expires`` = unix seconds, the table's TTL attribute. DynamoDB deletes expired items
  late (often within a few days), so every read here also filters on ``expires``.

No network call happens until the first method call: the boto3 client is made lazily.
The contract tests run against ``moto`` (an in-process fake of AWS). The deployed product uses
this store on real DynamoDB; the contract tests have not been run on a real table.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from agentic_reporting.core.store.base import (
    ADD,
    PUT,
    AddOptions,
    BruteForceNearest,
    Item,
    PutOptions,
    body_text,
    check_amounts,
    check_limit,
    check_names,
    is_expired,
    rising_number,
)

TTL_ATTRIBUTE = "expires"
RISING_ATTRIBUTE = "rising"
RISING_TRIES = 10
_NAMES = {"#b": "body", "#e": TTL_ATTRIBUTE}


def table_definition(table: str) -> dict[str, Any]:
    """``create_table`` arguments: the one shape the tests and (later) Terraform both use."""
    return {
        "TableName": table,
        "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"},
                      {"AttributeName": "sk", "KeyType": "RANGE"}],
        "AttributeDefinitions": [{"AttributeName": "pk", "AttributeType": "S"},
                                 {"AttributeName": "sk", "AttributeType": "S"}],
        "BillingMode": "PAY_PER_REQUEST",       # pay per request: costs nothing when idle
    }


def _num(x: float) -> str:
    """A number as DynamoDB wants it: a plain decimal string (no exponent, no NaN)."""
    return format(Decimal(repr(float(x))), "f")


class DynamoStore(BruteForceNearest):
    def __init__(self, table: str, client: Any = None, clock: Callable[[], float] = time.time) -> None:
        self.table = table
        self.clock = clock
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("dynamodb")
        return self._client

    @staticmethod
    def _key(owner: str, kind: str, key: str) -> dict[str, Any]:
        return {"pk": {"S": owner}, "sk": {"S": f"{kind}#{key}"}}

    @staticmethod
    def _expires(item: dict[str, Any]) -> int | None:
        e = item.get(TTL_ATTRIBUTE)
        return None if e is None else int(Decimal(e["N"]))

    @staticmethod
    def _body(item: dict[str, Any]) -> dict[str, Any]:
        """A document's body, or a counter item's counters as floats."""
        if "body" in item:
            return json.loads(item["body"]["S"])
        return {a[2:]: float(Decimal(v["N"])) for a, v in item.items() if a.startswith("c_")}

    def put(self, owner: str, kind: str, key: str, body: dict[str, Any],
            options: PutOptions = PUT) -> bool:
        check_names(owner, kind, key)
        item = {**self._key(owner, kind, key), "body": {"S": body_text(body)}}
        if options.expires_at is not None:
            item[TTL_ATTRIBUTE] = {"N": str(int(options.expires_at))}
        args: dict[str, Any] = {"TableName": self.table, "Item": item}
        number = rising_number(body, options)
        if number is not None:
            return self._put_rising(item, str(options.rising), number)
        if options.create_only:
            # Atomic: write only if no item, or the old one has expired but TTL has not removed it.
            args["ConditionExpression"] = "attribute_not_exists(pk) OR #e <= :now"
            args["ExpressionAttributeNames"] = {"#e": TTL_ATTRIBUTE}
            args["ExpressionAttributeValues"] = {":now": {"N": _num(self.clock())}}
        return self._put_if(args)

    def _put_if(self, args: dict[str, Any]) -> bool:
        try:
            self.client.put_item(**args)
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def _put_rising(self, item: dict[str, Any], name: str, number: int) -> bool:
        """The number is an attribute of its own too: a condition cannot look inside the body's text. An
        item that a plain ``put`` wrote has no such attribute: then its body is read, and the write holds
        only while that very body is still there."""
        item[RISING_ATTRIBUTE] = {"N": str(number)}
        first = {"TableName": self.table, "Item": item,
                 "ConditionExpression": "attribute_not_exists(pk) OR #r < :n OR #e <= :now",
                 "ExpressionAttributeNames": {"#r": RISING_ATTRIBUTE, "#e": TTL_ATTRIBUTE},
                 "ExpressionAttributeValues": {":n": {"N": str(number)}, ":now": {"N": _num(self.clock())}}}
        for _ in range(RISING_TRIES):
            if self._put_if(first):
                return True
            live = self.client.get_item(TableName=self.table, Key={"pk": item["pk"], "sk": item["sk"]},
                                        ConsistentRead=True).get("Item")
            if live is None:
                continue
            held = self._body(live).get(name)
            if held is not None and held >= number:
                return False
            if RISING_ATTRIBUTE not in live and self._put_if(
                    {"TableName": self.table, "Item": item,
                     "ConditionExpression": "attribute_not_exists(#r) AND #b = :seen",
                     "ExpressionAttributeNames": {"#r": RISING_ATTRIBUTE, "#b": "body"},
                     "ExpressionAttributeValues": {":seen": live["body"]}}):
                return True
        raise RuntimeError(f"the item changed {RISING_TRIES} times while it was written")

    def get(self, owner: str, kind: str, key: str) -> dict[str, Any] | None:
        check_names(owner, kind, key)
        item = self.client.get_item(TableName=self.table, Key=self._key(owner, kind, key),
                                    ConsistentRead=True).get("Item")
        if item is None or is_expired(self._expires(item), self.clock()):
            return None
        return self._body(item)

    def query(self, owner: str, kind: str, *, newest_first: bool = True,
              limit: int = 50, after: str | None = None) -> list[Item]:
        check_names(owner, kind)
        limit = check_limit(limit)
        now = self.clock()
        out: list[Item] = []
        args: dict[str, Any] = {
            "TableName": self.table, "ConsistentRead": True, "ScanIndexForward": not newest_first,
            "KeyConditionExpression": "pk = :o AND begins_with(sk, :p)",
            "ExpressionAttributeValues": {":o": {"S": owner}, ":p": {"S": f"{kind}#"}},
        }
        if after is not None:
            args["ExclusiveStartKey"] = self._key(owner, kind, after)
        # Expired items still in the table are skipped, so a page may come back short: keep
        # reading pages until we have ``limit`` live items or the partition ends.
        while len(out) < limit:
            page = self.client.query(**args, Limit=limit)
            for item in page.get("Items", []):
                if not is_expired(self._expires(item), now):
                    out.append((item["sk"]["S"].split("#", 1)[1], self._body(item)))
            if "LastEvaluatedKey" not in page:
                break
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return out[:limit]

    def delete(self, owner: str, kind: str, key: str) -> bool:
        check_names(owner, kind, key)
        old = self.client.delete_item(TableName=self.table, Key=self._key(owner, kind, key),
                                      ReturnValues="ALL_OLD").get("Attributes")
        return old is not None and not is_expired(self._expires(old), self.clock())

    def add(self, owner: str, kind: str, key: str, amounts: dict[str, float],
            options: AddOptions = ADD) -> dict[str, float] | None:
        check_names(owner, kind, key)
        check_amounts(amounts, options.limits)
        for _ in range(2):
            try:
                return self._add_once(owner, kind, key, amounts, options)
            except self.client.exceptions.ConditionalCheckFailedException:
                item = self.client.get_item(TableName=self.table, Key=self._key(owner, kind, key),
                                            ConsistentRead=True).get("Item")
                if item is None:
                    continue           # deleted between our write and our read: try again
                if is_expired(self._expires(item), self.clock()):
                    self._drop_expired(owner, kind, key, item)
                    continue           # start again from zero, as the other back ends do
                if "body" in item:
                    raise ValueError("add() on a document item: this key was written by put()") from None
                return None            # a limit was reached
        return None

    def _add_once(self, owner: str, kind: str, key: str, amounts: dict[str, float],
                  options: AddOptions) -> dict[str, float]:
        """One conditional ``UpdateItem``: DynamoDB checks the limits and adds, atomically.

        This is ``DynamoBudget.admit()`` from ``day_budget.py``, made general.
        """
        limits = options.limits or {}
        # One placeholder per counter (#c0, #c1, ...), shared by the ADD and the condition.
        ph = {name: f"#c{i}" for i, name in enumerate(sorted(set(amounts) | set(limits)))}
        names = dict(_NAMES) | {p: f"c_{name}" for name, p in ph.items()}
        values: dict[str, Any] = {":now": {"N": _num(self.clock())}}
        adds = []
        for i, (name, amount) in enumerate(sorted(amounts.items())):
            values[f":a{i}"] = {"N": _num(amount)}
            adds.append(f"{ph[name]} :a{i}")
        cond = ["attribute_not_exists(#b)", "(attribute_not_exists(#e) OR #e > :now)"]
        for i, (name, cap) in enumerate(sorted(limits.items())):
            c = ph[name]
            values[f":l{i}"] = {"N": _num(cap)}
            # A missing counter counts as 0: it passes when 0 < cap.
            cond.append(f"(attribute_not_exists({c}) OR {c} < :l{i})" if cap > 0 else f"{c} < :l{i}")
        update = "ADD " + ", ".join(adds)
        if options.expires_at is not None:
            update += " SET #e = :exp"
            values[":exp"] = {"N": str(int(options.expires_at))}
        out = self.client.update_item(
            TableName=self.table, Key=self._key(owner, kind, key), UpdateExpression=update,
            ConditionExpression=" AND ".join(cond), ExpressionAttributeNames=names,
            ExpressionAttributeValues=values, ReturnValues="ALL_NEW")
        return self._body(out["Attributes"])

    def _drop_expired(self, owner: str, kind: str, key: str, item: dict[str, Any]) -> None:
        """Delete an expired item TTL has not removed yet; only if nobody renewed it meanwhile."""
        with contextlib.suppress(self.client.exceptions.ConditionalCheckFailedException):
            self.client.delete_item(TableName=self.table, Key=self._key(owner, kind, key),
                                    ConditionExpression="#e = :old",
                                    ExpressionAttributeNames={"#e": TTL_ATTRIBUTE},
                                    ExpressionAttributeValues={":old": item[TTL_ATTRIBUTE]})
