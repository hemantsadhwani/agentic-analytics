"""Count every call into ``orjson`` during a test run. The suite fails if there is one.

Why: ``orjson`` is in the service image only because ``langgraph-sdk`` and ``langsmith`` require it.
On 16 Dec 2026 the dependency scan found four advisories in 3.13.0, the newest release
(PYSEC-2026-4403 to 4406: two heap overflows in ``dumps``, a key mix-up and a use-after-free in
``loads``). No fixed release existed that day. Each flaw needs data to reach ``loads`` or ``dumps``.
The product's own code never imports the library, and the parts of LangGraph that call it (the
remote client, the Valkey and SQLite stores) are parts we do not use.

This module turns that sentence into a check. ``conftest.py`` imports it before any test module,
so every later ``import orjson`` gets the counting copy. Nothing is blocked or changed: a call is
counted and passed through. If a change starts using ``ORJSONResponse``, a LangGraph store or the
remote client, the run fails and names the caller, and the advisories then apply to us.

Remove this file, and its two hooks in ``conftest.py``, when the pin moves to a fixed release.
"""

from __future__ import annotations

import collections
import sys
import traceback
import types

CALLS: collections.Counter[tuple[str, str, int]] = collections.Counter()
WATCHED = ("loads", "dumps")


def _counted(real, name: str):
    fn = getattr(real, name)

    def call(*args, **kwargs):
        caller = traceback.extract_stack(limit=2)[0]
        where = caller.filename.replace("\\", "/").split("site-packages/")[-1]
        CALLS[(name, where, caller.lineno or 0)] += 1
        return fn(*args, **kwargs)

    call.__name__ = name
    return call


def install() -> bool:
    """Put the counting copy in ``sys.modules``. False when the library is not installed."""
    try:
        import orjson as real
    except ImportError:
        return False
    if getattr(real, "__counted__", False):
        return True
    copy = types.ModuleType("orjson")
    for attr in dir(real):
        if not attr.startswith("__"):
            setattr(copy, attr, getattr(real, attr))
    for name in WATCHED:
        setattr(copy, name, _counted(real, name))
    copy.__counted__ = True
    sys.modules["orjson"] = copy
    return True


def report() -> str:
    """One line per caller, most calls first. Empty when nothing called the library."""
    return "\n".join(f"  {n} x orjson.{name} from {where}:{line}"
                     for (name, where, line), n in CALLS.most_common())
