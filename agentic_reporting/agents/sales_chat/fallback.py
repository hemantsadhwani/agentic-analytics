"""The reader may never make the product slower than a bound, or fail a question.

``FallbackReader`` runs the inner reader with a time limit. A timeout, an unavailable model,
a throttle or any other exception becomes a ``Reading`` with no request and the error in
words; ``chat`` then gives today's answer. The call that timed out finishes in the background
and is discarded (its cost is real; the latency the user sees is bounded).
"""

from __future__ import annotations

import contextvars
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from agentic_reporting.agents.sales_chat.reader import DEFAULT_TIMEOUT_S, Reading

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="reader")


class FallbackReader:
    def __init__(self, inner: Any, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        self.inner, self.timeout_s = inner, timeout_s
        self.model = getattr(inner, "model", "?")

    def read(self, question: str) -> Reading:
        t0 = time.perf_counter()
        caller = contextvars.copy_context()      # so the call's span joins the answer's trace
        fut = _POOL.submit(caller.run, self.inner.read, question)
        try:
            return fut.result(timeout=self.timeout_s)
        except FutureTimeout:
            err = f"timeout after {self.timeout_s:g} s"
        except Exception as e:  # noqa: BLE001  any failure means: answer as today
            err = f"{type(e).__name__}: {str(e)[:160]}"
        return Reading(None, self.model, error=err,
                       latency_ms=int((time.perf_counter() - t0) * 1000))
