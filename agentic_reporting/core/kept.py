"""A value that is built once and then given again for some seconds: for a public page that reads a lot.

    _VIEW = Kept(_build_view, seconds=60)
    _VIEW()          # builds it
    _VIEW()          # the same value, until it is 60 seconds old
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class Kept[T]:
    """Calls ``build`` at most once every ``seconds`` in this process. An error is not kept."""

    def __init__(self, build: Callable[[], T], seconds: float) -> None:
        self._build = build
        self._seconds = seconds
        self._lock = threading.Lock()
        self._found: tuple[float, T] | None = None

    def __call__(self) -> T:
        with self._lock:
            now = time.monotonic()
            if self._found is None or now - self._found[0] >= self._seconds:
                self._found = (now, self._build())
            return self._found[1]

    def forget(self) -> None:
        """The next call builds it again."""
        self._found = None
