"""The table in Amazon DynamoDB: one transaction per write, each condition named."""

from __future__ import annotations

import random
import time
from typing import Any

from demand_agent.taskstore.states import S, name
from demand_agent.taskstore.table import DAY_TTL_DAYS, Claims, Conflict, Entry, Row, Stale, Takeover

CONFLICT_TRIES = 4                # a write that met another transaction is tried this often


def _s(v: str) -> dict[str, str]:
    return {"S": v}


def _n(v: int | float) -> dict[str, str]:
    return {"N": str(int(v))}


def _reasons(exc: Any) -> list[str | None]:
    """Why DynamoDB canceled a transaction: one code per item, in the order the items were sent."""
    return [r.get("Code") for r in exc.response.get("CancellationReasons", [])]


class DynamoTable:
    """The table in DynamoDB, through the low-level client (strings in, strings out).

    Only item actions are used (GetItem, PutItem, UpdateItem, Query, and TransactWriteItems,
    which IAM authorises as those plus ConditionCheckItem): no Scan, no DeleteItem."""

    def __init__(self, table: str, client: Any = None) -> None:
        self.table = table
        self._client = client

    @property
    def client(self) -> Any:
        """The DynamoDB client, made on first use."""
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
                codes = _reasons(exc)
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
        """The stored task, or None when there is none or it has expired."""
        item = self.client.get_item(TableName=self.table, Key=self._task_key(task_id),
                                    ConsistentRead=True).get("Item")
        if item is None or int(item["ttl"]["N"]) < time.time():
            return None
        return Row(task_id=task_id, body=item["body"]["S"], state=item["state"]["S"],
                   ver=int(item["ver"]["N"]), created=item["created"]["S"],
                   ctx=item.get("ctx", {}).get("S", ""), lock=item.get("lock", {}).get("S"),
                   updated=item.get("updated", {}).get("S", ""))

    def _claim_items(self, row: Row, ttl: int, claims: Claims, now: float,
                     takeover: Takeover | None) -> list[dict[str, Any]]:
        """What opening a review claims: the message, the series and month, a place in the day."""
        live = {":now": _n(now)}
        free = "attribute_not_exists(pk) OR closed = :yes OR #t < :now"
        mine = {**live, ":yes": {"BOOL": True}}
        if takeover is not None:               # the claim may also be the older review's
            free += " OR task_id = :old"
            mine[":old"] = _s(takeover.holder)
        return [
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

    def _new_task_items(self, row: Row, ttl: int) -> list[dict[str, Any]]:
        """The task itself, and its line in the index."""
        task_item = {**self._task_key(row.task_id), "body": _s(row.body), "state": _s(row.state),
                     "ver": _n(row.ver), "created": _s(row.created), "updated": _s(row.created),
                     "ctx": _s(row.ctx), "ttl": _n(ttl)}
        if row.lock:
            task_item["lock"] = _s(row.lock)
        return [
            {"Put": {"TableName": self.table, "Item": task_item,
                     "ConditionExpression": "attribute_not_exists(pk)"}},
            {"Put": {"TableName": self.table, "Item": {
                "pk": _s("index"), "sk": _s(f"{row.created}#{row.task_id}"),
                "task_id": _s(row.task_id), "state": _s(row.state), "ctx": _s(row.ctx),
                "updated": _s(row.created), "ttl": _n(ttl)}}},
        ]

    def _update_items(self, old: Row, body: str, state: str, updated: str) -> list[dict[str, Any]]:
        """The next version of a stored task, if its ``ver`` is still the one read, and its index line."""
        return [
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

    def create(self, row: Row, ttl: int, claims: Claims | None, now: float,
               takeover: Takeover | None = None) -> None:
        """Store a new task with everything it claims, in one transaction. Raises ``Conflict``."""
        items = self._claim_items(row, ttl, claims, now, takeover) if claims is not None else []
        items += self._new_task_items(row, ttl)
        waiting = takeover.old if takeover is not None and claims is not None else None
        if waiting is not None and takeover is not None:     # canceled in this transaction
            canceled = name(S.TASK_STATE_CANCELED)
            items += self._update_items(waiting, takeover.body, canceled, takeover.updated)
        try:
            self._transact(items)
        except self.client.exceptions.TransactionCanceledException as exc:
            conflict = self._conflict(exc, claims)
            if conflict is None:
                raise                        # not a condition: a real error, let it surface
            raise conflict from None

    def _conflict(self, exc: Any, claims: Claims | None) -> Conflict | None:
        """Which claim refused the new task, and who holds it; None when no condition failed."""
        failed = [i for i, code in enumerate(_reasons(exc)) if code == "ConditionalCheckFailed"]
        if not failed:
            return None
        # The order of the items in the transaction, which is the order of precedence. The last two
        # are there for a takeover only: the waiting review changed, so it holds the claim still.
        kinds = ["message", "open", "cap"] if claims is not None else []
        kinds += ["exists", "exists", "open", "open"]
        kind = kinds[failed[0]]
        if claims is not None and kind == "message":
            return Conflict(kind, self.holder("msg", claims.message))
        if claims is not None and kind == "open":
            return Conflict(kind, self.holder("open", claims.open))
        return Conflict(kind)

    def write(self, old: Row, body: str, state: str, updated: str, close_lock: bool) -> None:
        """Write the next version of a task, and close its open claim when it ends. Raises ``Stale``."""
        items = self._update_items(old, body, state, updated)
        if close_lock and old.lock:
            items.append({"Update": {
                "TableName": self.table, "Key": self._claim_key("open", old.lock),
                "UpdateExpression": "SET closed = :yes", "ConditionExpression": "task_id = :id",
                "ExpressionAttributeValues": {":yes": {"BOOL": True}, ":id": _s(old.task_id)}}})
        try:
            self._transact(items)
        except self.client.exceptions.TransactionCanceledException as exc:
            reasons = _reasons(exc)
            if reasons and reasons[0] == "ConditionalCheckFailed":
                raise Stale(old.task_id) from None
            if len(reasons) > 2 and reasons[2] == "ConditionalCheckFailed":
                # A newer review took the claim (this one's lock had expired): write without it.
                return self.write(old, body, state, updated, close_lock=False)
            raise

    def holder(self, kind: str, key: str) -> str | None:
        """The task that holds a claim (``msg`` or ``open``), or None."""
        item = self.client.get_item(TableName=self.table, Key=self._claim_key(kind, key),
                                    ConsistentRead=True).get("Item")
        return item["task_id"]["S"] if item else None

    def index(self, now: float) -> list[Entry]:
        """Every live line of the index, newest first."""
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
