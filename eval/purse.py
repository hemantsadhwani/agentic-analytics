"""One run's money: counts what the models of a run really cost, and stops the run at its limit.

    purse = Purse(max_usd=0.10)
    with recorded.metered(purse.pay_for):         # below the recorded replies: a reply read back is free
        ...
    purse.spent_usd
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class PurseEmpty(SystemExit):
    """The limit is reached. It ends the run: code that catches ``Exception`` would go on without the model,
    and the run would then measure something else."""


class Purse:
    """Money for one run. The check is before a call, so calls already on their way may pass the limit."""

    def __init__(self, max_usd: float) -> None:
        self.max_usd, self.spent_usd = max_usd, 0.0
        self._lock = threading.Lock()
        self._refused = False

    def pay_for(self, provider: Any) -> PaidModel:
        """``provider``, with every call paid from this purse."""
        return PaidModel(provider, self)

    def before_call(self) -> None:
        """``PurseEmpty`` when nothing is left."""
        if self.spent_usd >= self.max_usd:
            self._refused = True
            raise PurseEmpty(self._words())

    def after_call(self, usd: float) -> None:
        """Take one call's list price."""
        with self._lock:
            self.spent_usd += usd

    def confirm(self) -> None:
        """``PurseEmpty`` when a call was refused, also on a thread whose error nobody saw."""
        if self._refused:
            raise PurseEmpty(self._words())

    def _words(self) -> str:
        return f"stopped: ${self.spent_usd:.4f} spent, the limit is ${self.max_usd:.2f}"


class PaidModel:
    """A provider that pays from a ``Purse``. Callers see no other difference."""

    def __init__(self, provider: Any, purse: Purse) -> None:
        self.provider, self.purse = provider, purse
        self.name, self.model = provider.name, provider.model

    def __getattr__(self, item: str) -> Any:
        """Anything else a caller reads. ``pick_tool`` is there only when the provider has its own."""
        found = getattr(self.__dict__["provider"], item)
        return (lambda **call: self._paid(found, call)) if item == "pick_tool" else found

    def complete(self, **call: Any) -> Any:
        """One model call, as ``providers.base.Provider`` defines it."""
        return self._paid(self.provider.complete, call)

    def _paid(self, send: Callable[..., Any], call: dict[str, Any]) -> Any:
        self.purse.before_call()
        reply = send(**call)
        self.purse.after_call(float(reply.cost_usd or 0.0))
        return reply
