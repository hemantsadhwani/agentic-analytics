"""The guard on orjson (orjson_guard.py): it counts, it passes calls on, and our code never imports it."""

from __future__ import annotations

import collections
import re
from pathlib import Path

import orjson_guard
import pytest

ROOT = Path(__file__).resolve().parent.parent
PRODUCT = ("agentic_reporting", "demand_agent", "forecasting", "infra", "eval", "samples")


def test_a_call_is_counted_and_still_answers():
    orjson = pytest.importorskip("orjson")
    before = collections.Counter(orjson_guard.CALLS)
    try:
        assert orjson.loads(orjson.dumps({"a": [1, "b"]})) == {"a": [1, "b"]}
        new = orjson_guard.CALLS - before
        assert sorted(name for name, _, _ in new) == ["dumps", "loads"]
        assert all(where.endswith("test_orjson_guard.py") for _, where, _ in new)
        assert "orjson.dumps from" in orjson_guard.report()
    finally:
        # These two calls are this test's own, not the product's: the run must not fail on them.
        orjson_guard.CALLS.clear()
        orjson_guard.CALLS.update(before)


def test_the_rest_of_the_library_is_untouched():
    orjson = pytest.importorskip("orjson")
    assert orjson.__counted__ is True
    assert issubclass(orjson.JSONDecodeError, ValueError)
    assert isinstance(orjson.OPT_INDENT_2, int)


def test_our_own_code_never_imports_orjson():
    pattern = re.compile(r"^\s*(import|from)\s+orjson\b", re.MULTILINE)
    found = [str(path.relative_to(ROOT)) for folder in PRODUCT
             for path in (ROOT / folder).rglob("*.py")
             if "build" not in path.relative_to(ROOT).parts
             and pattern.search(path.read_text(encoding="utf-8", errors="ignore"))]
    assert found == []
