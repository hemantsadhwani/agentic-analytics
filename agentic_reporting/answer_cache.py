"""A question somebody already asked is answered without a model. OFF unless ``ANSWER_CACHE`` is set.

    answer = answer_cache.ask(question, db, sql_provider, answer_provider, options=options)

The same call as ``chat.ask``. With ``ANSWER_CACHE=redis://...`` (Redis, or Amazon's Valkey) it looks
for the answer first, and keeps a new one for ``KEEP_SECONDS``. It is part of the design for one
million users (ADR-0044) and is not run today: a cache server bills while nobody asks.

**What may be kept.** Only an answered question about the sales tables. Everybody may see those, and
they change only with a release. Never kept: documents (some are for one group only, and uploads
change them), forecasts and graph answers (their stores change on their own), investigations,
refusals, questions back to the user. The signed-in chat uses it only for a message asked as it
stands: not for a follow-up, and not when a saved word was put in (``session``).

**Why an old answer cannot come back.** Nothing is searched for and deleted. The key holds a
fingerprint of everything the answer depends on: the data file, the definitions in ``specs/``, the
code, the models and the version of the learned names (ADR-0046). If one of them changes, the key
changes, and the old answer is never found again. Only the exact question matches: "in 2012" and
"in 2013" are near each other for a machine that compares meanings.

**When the cache is down,** the question is answered as if there were none.
"""

from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from agentic_reporting import chat, jsonlines, progress
from agentic_reporting.learning.targets import vocabulary_of

KEEP_SECONDS = 24 * 3600
WAIT_SECONDS = 0.3                # a cache that is slower than this is not worth waiting for
_PACKAGE = Path(__file__).resolve().parent
_MODELS = ("LLM_MODEL", "BACKUP_MODEL", "READER_MODEL_ID")


@lru_cache(maxsize=1)
def _client(url: str) -> Any:
    import redis
    return redis.Redis.from_url(url, socket_timeout=WAIT_SECONDS, socket_connect_timeout=WAIT_SECONDS)


@lru_cache(maxsize=4)
def _fingerprint(db: str, changed: float) -> str:
    """One hash over the data file, the specs and the code (read once per process and data file)."""
    seen = hashlib.sha256()
    for path in [Path(db), *sorted((_PACKAGE.parent / "specs").glob("**/*.yaml")),
                 *sorted(_PACKAGE.glob("**/*.py"))]:
        seen.update(hashlib.sha256(path.read_bytes()).digest())
    return seen.hexdigest()


def key_for(question: str, db: str | Path, options: chat.AskOptions) -> str:
    """The key of one question here and now. Upper case and extra spaces do not matter."""
    parts = [" ".join(question.lower().split()), options.metric, options.investigator is not None,
             str(options.metrics_path), [os.environ.get(name) for name in _MODELS],
             _fingerprint(str(db), Path(db).stat().st_mtime)]
    if options.learned is not None:       # the version, and this person's reading (a trial word or not)
        parts += [options.learned.versions, options.learned.read(question, vocabulary_of(db)).question]
    return "answer:" + hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def may_keep(answer: chat.ChatAnswer) -> bool:
    """Only an answer from the sales tables whose numbers passed the checks."""
    failed_check = (answer.check or {}).get("ok") is False
    return answer.status == "answered" and answer.route == "sql" and not failed_check


def ask(question: str, db: str | Path, sql_provider: Any, answer_provider: Any = None, *,
        options: chat.AskOptions) -> chat.ChatAnswer:
    """``chat.ask``, or the answer it gave before."""
    url = os.environ.get("ANSWER_CACHE")
    if not url:
        return chat.ask(question, db, sql_provider, answer_provider, options=options)
    key = key_for(question, db, options)
    kept = _read(url, key)
    if kept is not None:
        if not kept.learned:              # with a learned name it is the question as it was read
            kept.question = question
        chat._Audit(options.audit).write(kept, {**(options.audit_extra or {}), "cached": True})
        return kept
    answer = chat.ask(question, db, sql_provider, answer_provider, options=options)
    if may_keep(answer):
        _write(url, key, answer)
    return answer


def _read(url: str, key: str) -> chat.ChatAnswer | None:
    """The kept answer, at no cost and no tokens; None when there is none or the cache is down."""
    try:
        with progress.stage("answer_cache"):
            text = _client(url).get(key)
        if text is None:
            return None
        free = {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0, "latency_ms": 0}
        return chat.ChatAnswer(**{**json.loads(text), **free})
    except Exception as e:  # noqa: BLE001  a cache is never worth an answer
        jsonlines.emit({"event": "answer_cache_failed", "step": "read", "error": type(e).__name__})
        return None


def _write(url: str, key: str, answer: chat.ChatAnswer) -> None:
    try:
        _client(url).set(key, json.dumps(answer.to_dict()), ex=KEEP_SECONDS)
    except Exception as e:  # noqa: BLE001  the answer is already there; only the next one is slower
        jsonlines.emit({"event": "answer_cache_failed", "step": "write", "error": type(e).__name__})
