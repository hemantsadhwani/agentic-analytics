"""The table in Amazon DynamoDB: one transaction per write, each condition named."""

from __future__ import annotations

import random
import time
from typing import Any

from demand_agent.taskstore.states import S, name
from demand_agent.taskstore.table import DAY_TTL_DAYS, Claims, Conflict, Entry, Row, Stale, Takeover

CONFLICT_TRIES = 4                # a write that met another transaction is tried this often
_N = {"#s": "state", "#t": "ttl"}        # both are DynamoDB reserved words


def _s(v: str) -> dict[str, str]:
    return {"S": v}


def _n(v: int | float) -> dict[str, str]:
    return {"N": str(int(v))}


class DynamoTable:
    """The table in DynamoDB, through the low-level client (strings in, strings out).

    Only item actions are used (GetItem, PutItem, UpdateItem, Query, and TransactWriteItems,
    which IAM authorises as those plus ConditionCheckItem): no Scan, no DeleteItem."""

    def __init__(self, table: str, client: Any = None) -> None:
        self.table = table
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            self._client = boto3.client("dynamodb")
        return self._client

    def _transact(self, items: list[dict[str, Any]]) -> None:
        """One transaction. A clash with another transaction on the same item is not a failed
        condition (nothing was decided), so it is tried again; anything else is raised."""
        for attempt in range(1, CONFLICT_TRIES + 1):
            try:
                self.client.transact_write_items(TransactItems=items)
                return
            except self.client.exceptions.TransactionCanceledException as exc:
                codes = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
                clash = "TransactionConflict" in codes and "ConditionalCheckFailed" not in codes
                if not clash or attempt == CONFLICT_TRIES:
                    raise
                time.sleep(random.uniform(0.02, 0.05) * 2 ** attempt)  # noqa: S311  jitter, not a secret

    @staticmethod
    def _task_key(task_id: str) -> dict[str, Any]:
        return {"pk": _s(f"task#{task_id}"), "sk": _s("task")}

    @staticmethod
    def _claim_key(kind: str, key: str) -> dict[str, Any]:
        return {"pk": _s(f"{kind}#{key}"), "sk": _s("claim")}

    def read(self, task_id: str) -> Row | None:
        item = self.client.get_item(TableName=self.table, Key=self._task_key(task_id),
                                    ConsistentRead=True).get("Item")
        if item is None or int(item["ttl"]["N"]) < time.time():
            return None
        return Row(task_id=task_id, body=item["body"]["S"], state=item["state"]["S"],
                   ver=int(item["ver"]["N"]), created=item["created"]["S"],
                   ctx=item.get("ctx", {}).get("S", ""), lock=item.get("lock", {}).get("S"),
                   updated=item.get("updated", {}).get("S", ""))

    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None:
        items: list[dict[str, Any]] = []
        if claims is not None:
            live = {":now": _n(now)}
            free = "attribute_not_exists(pk) OR closed = :yes OR #t < :now"
            mine = {**live, ":yes": {"BOOL": True}}
            if takeover is not None:               # the claim may also be the older review's
                free += " OR task_id = :old"
                mine[":old"] = _s(takeover.holder)
            items += [
                {"Put": {"TableName": self.table, "Item": {
                    **self._claim_key("msg", claims.message), "task_id": _s(row.task_id),
                    "ttl": _n(ttl)},
                    "ConditionExpression": "attribute_not_exists(pk) OR #t < :now",
                    "ExpressionAttributeNames": {"#t": "ttl"}, "ExpressionAttributeValues": live}},
                {"Put": {"TableName": self.table, "Item": {
                    **self._claim_key("open", claims.open), "task_id": _s(row.task_id),
                    "closed": {"BOOL": False}, "ttl": _n(ttl)},
                    "ConditionExpression": free,
                    "ExpressionAttributeNames": {"#t": "ttl"},
                    "ExpressionAttributeValues": mine}},
                {"Update": {"TableName": self.table,
                            "Key": {"pk": _s(f"day#{claims.day}"), "sk": _s("count")},
                            "UpdateExpression": "ADD n :one SET #t = :ttl",
                            "ConditionExpression": "attribute_not_exists(n) OR n < :cap",
                            "ExpressionAttributeNames": {"#t": "ttl"},
                            "ExpressionAttributeValues": {
                                ":one": _n(1), ":cap": _n(claims.cap),
                                ":ttl": _n(now + DAY_TTL_DAYS * 86400)}}},
            ]
        task_item = {**self._task_key(row.task_id), "body": _s(row.body), "state": _s(row.state),
                     "ver": _n(row.ver), "created": _s(row.created), "updated": _s(row.created),
                     "ctx": _s(row.ctx), "ttl": _n(ttl)}
        if row.lock:
            task_item["lock"] = _s(row.lock)
        items += [
            {"Put": {"TableName": self.table, "Item": task_item,
                     "ConditionExpression": "attribute_not_exists(pk)"}},
            {"Put": {"TableName": self.table, "Item": {
                "pk": _s("index"), "sk": _s(f"{row.created}#{row.task_id}"),
                "task_id": _s(row.task_id), "state": _s(row.state), "ctx": _s(row.ctx),
                "updated": _s(row.created), "ttl": _n(ttl)}}},
        ]
        old = takeover.old if takeover is not None and claims is not None else None
        if old is not None and takeover is not None:
            canceled = name(S.TASK_STATE_CANCELED)
            items += [                       # the waiting review, canceled in this transaction
                {"Update": {"TableName": self.table, "Key": self._task_key(old.task_id),
                            "UpdateExpression": "SET body = :b, #s = :s, ver = :nv, updated = :u",
                            "ConditionExpression": "ver = :v",
                            "ExpressionAttributeNames": {"#s": "state"},
                            "ExpressionAttributeValues": {
                                ":b": _s(takeover.body), ":s": _s(canceled),
                                ":nv": _n(old.ver + 1), ":v": _n(old.ver),
                                ":u": _s(takeover.updated)}}},
                {"Update": {"TableName": self.table,
                            "Key": {"pk": _s("index"), "sk": _s(f"{old.created}#{old.task_id}")},
                            "UpdateExpression": "SET #s = :s, updated = :u",
                            "ConditionExpression": "attribute_exists(pk)",
                            "ExpressionAttributeNames": {"#s": "state"},
                            "ExpressionAttributeValues": {":s": _s(canceled),
                                                          ":u": _s(takeover.updated)}}},
            ]
        try:
            self._transact(items)
        except self.client.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            failed = [i for i, code in enumerate(reasons) if code == "ConditionalCheckFailed"]
            kinds = (["message", "open", "cap"] if claims is not None else []) + ["exists", "exists"]
            if old is not None:
                kinds += ["open", "open"]    # the waiting review changed: it holds the claim still
            if not failed:
                raise                        # not a condition: a real error, let it surface
            kind = kinds[failed[0]]          # the order above is the order of precedence
            held = {"message": ("msg", claims.message if claims else ""),
                    "open": ("open", claims.open if claims else "")}.get(kind)
            raise Conflict(kind, self.holder(*held) if held else None) from None

    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None:
        items: list[dict[str, Any]] = [
            {"Update": {"TableName": self.table, "Key": self._task_key(old.task_id),
                        "UpdateExpression": "SET body = :b, #s = :s, ver = :nv, updated = :u",
                        "ConditionExpression": "ver = :v",
                        "ExpressionAttributeNames": {"#s": "state"},
                        "ExpressionAttributeValues": {":b": _s(body), ":s": _s(state),
                                                      ":nv": _n(old.ver + 1), ":v": _n(old.ver),
                                                      ":u": _s(updated)}}},
            {"Update": {"TableName": self.table,
                        "Key": {"pk": _s("index"), "sk": _s(f"{old.created}#{old.task_id}")},
                        "UpdateExpression": "SET #s = :s, updated = :u",
                        "ConditionExpression": "attribute_exists(pk)",
                        "ExpressionAttributeNames": {"#s": "state"},
                        "ExpressionAttributeValues": {":s": _s(state), ":u": _s(updated)}}},
        ]
        if close_lock and old.lock:
            items.append({"Update": {
                "TableName": self.table, "Key": self._claim_key("open", old.lock),
                "UpdateExpression": "SET closed = :yes", "ConditionExpression": "task_id = :id",
                "ExpressionAttributeValues": {":yes": {"BOOL": True}, ":id": _s(old.task_id)}}})
        try:
            self._transact(items)
        except self.client.exceptions.TransactionCanceledException as exc:
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons", [])]
            if reasons and reasons[0] == "ConditionalCheckFailed":
                raise Stale(old.task_id) from None
            if len(reasons) > 2 and reasons[2] == "ConditionalCheckFailed":
                # A newer review took the claim (this one's lock had expired): write without it.
                return self.write(old, body, state, updated, close_lock=False)
            raise

    def holder(self, kind: str, key: str) -> str | None:
        item = self.client.get_item(TableName=self.table, Key=self._claim_key(kind, key),
                                    ConsistentRead=True).get("Item")
        return item["task_id"]["S"] if item else None

    def index(self, now: float) -> list[Entry]:
        args: dict[str, Any] = {
            "TableName": self.table, "ConsistentRead": True, "ScanIndexForward": False,
            "KeyConditionExpression": "pk = :p", "ExpressionAttributeValues": {":p": _s("index")}}
        out: list[Entry] = []
        while True:
            page = self.client.query(**args)
            for it in page.get("Items", []):
                if int(it["ttl"]["N"]) >= now:
                    out.append(Entry(sk=it["sk"]["S"], task_id=it["task_id"]["S"],
                                     state=it["state"]["S"], ctx=it.get("ctx", {}).get("S", ""),
                                     updated=it.get("updated", {}).get("S", "")))
            if "LastEvaluatedKey" not in page:
                return out
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]
