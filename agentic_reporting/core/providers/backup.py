"""When the main model cannot answer, the same call goes once to a backup model.

    BackupProvider(main, backup).complete(...)      # main; if it is down or busy, backup

``router.get_provider`` builds one when ``BACKUP_MODEL`` is set (Terraform: ``backup.tf``). Each of
the two then gets one try: a second try at a busy model costs the seconds the backup needs, and one
``/api`` answer has 29 seconds in all.

* **Which failures.** The model is throttled, down, too slow, gone (retired) or not allowed. A bad
  request is our own mistake: it would fail on the backup too, so it is raised as before.
* **The answer's checks do not change.** Every number and citation is still checked by code,
  whichever model wrote the words. The reply carries the model that really answered, and its price,
  so the audit line and the daily budget are right.
* **Never silent.** Each switch writes a ``model_backup`` line and counts ``ModelBackups``, which an
  alarm watches: a backup that hides a broken main model for weeks is a worse bug than an outage.
"""

from __future__ import annotations

from typing import Any

from agentic_reporting.core import jsonlines, metrics

# Bedrock's error codes for "not now" and "not this model" (Converse API reference).
SWITCH_ON = frozenset({
    "ThrottlingException", "TooManyRequestsException", "ServiceQuotaExceededException",
    "ServiceUnavailableException", "InternalServerException", "ModelNotReadyException",
    "ModelTimeoutException", "ModelErrorException", "ResourceNotFoundException",
    "AccessDeniedException",
})


def cannot_answer(error: Exception) -> bool:
    """True when the model, or the way to it, failed; False when the request itself was wrong."""
    from botocore.exceptions import ClientError, HTTPClientError
    from botocore.exceptions import ConnectionError as NoConnection
    if isinstance(error, ClientError):
        return error.response.get("Error", {}).get("Code", "") in SWITCH_ON
    return isinstance(error, (HTTPClientError, NoConnection))      # not reached, or no answer in time


class BackupProvider:
    """Two providers behind the one provider interface; ``name`` and ``model`` are the main one's."""

    def __init__(self, main: Any, backup: Any) -> None:
        self.main, self.backup = main, backup

    @property
    def name(self) -> str:
        return self.main.name

    @property
    def model(self) -> str:
        return self.main.model

    def complete(self, **kw: Any) -> Any:
        return self._call("complete", kw)

    def pick_tool(self, **kw: Any) -> Any:
        return self._call("pick_tool", kw)

    def _call(self, method: str, kw: dict[str, Any]) -> Any:
        try:
            return getattr(self.main, method)(**kw)
        except Exception as e:
            if not cannot_answer(e):
                raise
            code = (getattr(e, "response", None) or {}).get("Error", {}).get("Code") or type(e).__name__
        jsonlines.emit({"event": "model_backup", "from": self.main.model, "to": self.backup.model,
                        "error": code})
        metrics.count("ModelBackups")
        return getattr(self.backup, method)(**kw)
