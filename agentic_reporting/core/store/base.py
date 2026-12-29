"""The one state interface (ADR-0020) and the checks every back end shares.

An item is addressed by three names: ``(owner, kind, key)``.

* ``owner`` is the partition (ADR-0019): ``"org"`` (or one of its parts, ``shard_owner``) or
  ``"u:<user id>"``. Every method takes
  it first, and no method reads across owners. That is the isolation design.
* ``kind`` groups items of one sort: ``chat_turn``, ``report_run``, ``budget``.
* ``key`` names one item inside an owner's kind. Callers that want time order use keys that
  sort by time (``2026-12-05T10:30:00Z-...``), because ``query`` orders by key.

An item is either a **document** (written by ``put``: any JSON object) or a **counter**
(written by ``add``: a dict of floats). Do not mix the two on one key: ``add`` on a document
raises ``ValueError``.

Every back end calls ``check_names`` before it touches storage, so a bad name fails the same
way everywhere.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Protocol

from agentic_reporting.core.identity import ORG, valid_user_id

MAX_LIMIT = 200          # most items one query returns
MAX_K = 50               # most neighbours one nearest() returns
_KIND = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ORG_PART = re.compile(re.escape(ORG) + r"\.[1-9][0-9]?")
_COUNTER = _KIND         # counter names follow the same rule as kinds
_BAD_KEY_CHAR = re.compile(r"[#\x00-\x1f\x7f]")    # '#' joins kind and key in DynamoDB

_NO_KEY = object()                                 # "check owner and kind only"
Item = tuple[str, dict[str, Any]]                  # (key, body)
Hit = tuple[str, dict[str, Any], float]            # (key, body, cosine similarity)


@dataclass(frozen=True)
class PutOptions:
    """How ``put`` writes: ``create_only`` refuses to replace a live item (``put`` returns
    False); ``expires_at`` (unix seconds) is when the item is gone, None = never. ``rising`` names
    a whole number in the body that may only go up: a write whose number is not higher than the one
    in the live item's body is refused (False), so a late writer cannot undo a newer one. A plain ``put``
    may set any number; the next rising write is compared with that one."""
    create_only: bool = False
    expires_at: int | None = None
    rising: str | None = None


@dataclass(frozen=True)
class AddOptions:
    """How ``add`` counts: ``limits`` caps counters (the add is refused when one is already at
    its cap); ``expires_at`` (unix seconds) sets when the item is gone, None = keep the old one."""
    limits: dict[str, float] | None = None
    expires_at: int | None = None


PUT = PutOptions()       # the plain write: replace, never expire
ADD = AddOptions()       # the plain count: no cap, keep the expiry


class StateStore(Protocol):
    def put(self, owner: str, kind: str, key: str, body: dict[str, Any],
            options: PutOptions = PUT) -> bool: ...

    def get(self, owner: str, kind: str, key: str) -> dict[str, Any] | None: ...

    def query(self, owner: str, kind: str, *, newest_first: bool = True,
              limit: int = 50, after: str | None = None) -> list[Item]:
        """At most ``limit`` items in key order. ``after``: start behind this key, to read on."""

    def delete(self, owner: str, kind: str, key: str) -> bool: ...

    def add(self, owner: str, kind: str, key: str, amounts: dict[str, float],
            options: AddOptions = ADD) -> dict[str, float] | None: ...

    def nearest(self, owner: str, kind: str, vector: list[float], k: int = 3) -> list[Hit]: ...


# --- checks -------------------------------------------------------------------------------

def shard_owner(n: int) -> str:
    """Part ``n`` of what everybody shares: ``org``, ``org.1``, ``org.2``, ... For rows that every
    answer writes: one owner is one DynamoDB partition, and that takes 1,000 writes a second."""
    return ORG if n == 0 else f"{ORG}.{n}"


def valid_owner(owner: object) -> bool:
    """``"org"`` or a part of it, or ``"u:"`` followed by a valid user id."""
    if owner == ORG or (isinstance(owner, str) and _ORG_PART.fullmatch(owner)):
        return True
    return isinstance(owner, str) and owner.startswith("u:") and valid_user_id(owner[2:])


def check_names(owner: object, kind: object, key: object = _NO_KEY) -> None:
    """Raise ``ValueError`` on a bad owner, kind or key. With no ``key``, checks owner and kind only."""
    if not valid_owner(owner):
        raise ValueError(f"bad owner: {owner!r} (want 'org' or 'u:<user id>')")
    if not isinstance(kind, str) or _KIND.fullmatch(kind) is None:
        raise ValueError(f"bad kind: {kind!r} (want [a-z][a-z0-9_]{{0,31}})")
    if key is _NO_KEY:
        return
    if not isinstance(key, str) or not 1 <= len(key) <= 200 or _BAD_KEY_CHAR.search(key):
        raise ValueError(f"bad key: {key!r} (1 to 200 chars, no '#', no control characters)")


def body_text(body: object) -> str:
    """The body as JSON text; ``ValueError`` if it is not a JSON object with string keys.

    NaN and infinity are refused: they are not JSON, and Postgres and DynamoDB reject them.
    """
    if not isinstance(body, dict) or not all(isinstance(k, str) for k in body):
        raise ValueError("body must be a dict with string keys")
    try:
        return json.dumps(body, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ValueError(f"body is not JSON-serialisable: {e}") from e


def rising_number(body: dict[str, Any], options: PutOptions) -> int | None:
    """The body's number that may only go up, or None when the write does not ask for one."""
    if options.rising is None:
        return None
    if options.create_only:
        raise ValueError("create_only and rising do not go together")
    number = body.get(options.rising)
    if _COUNTER.fullmatch(options.rising) is None or type(number) is not int:
        raise ValueError(f"a rising write needs a whole number under {options.rising!r}, got {number!r}")
    return number


def check_limit(limit: int) -> int:
    """A query limit of at least 1, capped at ``MAX_LIMIT``."""
    if not isinstance(limit, int) or limit < 1:
        raise ValueError(f"limit must be a positive int, got {limit!r}")
    return min(limit, MAX_LIMIT)


def check_amounts(amounts: object, limits: object) -> None:
    """Counter names follow the kind rule; every amount and limit is a finite number."""
    for label, d in (("amounts", amounts), ("limits", limits or {})):
        if not isinstance(d, dict):
            raise ValueError(f"{label} must be a dict")
        for name, v in d.items():
            if not isinstance(name, str) or _COUNTER.fullmatch(name) is None:
                raise ValueError(f"bad counter name in {label}: {name!r}")
            if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
                raise ValueError(f"{label}[{name!r}] must be a finite number, got {v!r}")
    if not amounts:
        raise ValueError("amounts must name at least one counter")


def is_expired(expires_at: int | None, now: float) -> bool:
    """An item expires at ``expires_at`` (unix seconds): from that second on it is gone."""
    return expires_at is not None and expires_at <= now


def apply_add(current: dict[str, Any], amounts: dict[str, float],
              limits: dict[str, float] | None) -> dict[str, float] | None:
    """The counter rule, in one place for the back ends that compute in Python.

    ``current`` is the item's body now (``{}`` if absent). The amounts are applied only if,
    before the add, every limited counter is below its limit. Returns the new totals, or
    ``None`` to mean "refused, change nothing".
    """
    totals: dict[str, float] = {}
    for name, v in current.items():
        if isinstance(v, bool) or not isinstance(v, int | float):
            raise ValueError("add() on a document item: this key was written by put()")
        totals[name] = float(v)
    for name, cap in (limits or {}).items():
        if not totals.get(name, 0.0) < cap:
            return None
    for name, v in amounts.items():
        totals[name] = totals.get(name, 0.0) + float(v)
    return totals


# --- similarity ---------------------------------------------------------------------------

def check_vector(vector: object, k: object) -> int:
    if not isinstance(vector, list) or not vector or not all(
            isinstance(x, int | float) and not isinstance(x, bool) for x in vector):
        raise ValueError("vector must be a non-empty list of numbers")
    if not isinstance(k, int) or k < 1:
        raise ValueError(f"k must be a positive int, got {k!r}")
    return min(k, MAX_K)


def embedding_of(body: dict[str, Any]) -> list[float] | None:
    """The body's ``"embedding"`` if it is a non-empty list of numbers, else ``None``."""
    e = body.get("embedding")
    if isinstance(e, list) and e and all(
            isinstance(x, int | float) and not isinstance(x, bool) for x in e):
        return [float(x) for x in e]
    return None


def cosine(a: list[float], b: list[float]) -> float | None:
    """Cosine similarity of two equal-length vectors; ``None`` if either has zero length."""
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return None
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


class BruteForceNearest:
    """``nearest`` in plain Python, for back ends with no vector index.

    It scores the owner's newest ``MAX_LIMIT`` items of the kind (by key). That is honest at
    this size, a few hundred items per owner: 200 cosines of 1024 numbers take milliseconds.
    Items with no embedding, or an embedding of another length, are skipped.
    """

    def nearest(self, owner: str, kind: str, vector: list[float], k: int = 3) -> list[Hit]:
        check_names(owner, kind)
        k = check_vector(vector, k)
        q = [float(x) for x in vector]
        hits: list[Hit] = []
        for key, body in self.query(owner, kind, limit=MAX_LIMIT):      # type: ignore[attr-defined]
            e = embedding_of(body)
            if e is None or len(e) != len(q):
                continue
            sim = cosine(q, e)
            if sim is not None:
                hits.append((key, body, sim))
        hits.sort(key=lambda h: (-h[2], h[0]))
        return hits[:k]
