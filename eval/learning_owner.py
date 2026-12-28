"""The owner answers for the words that wait, on one local web page (ADR-0046, the third proof).

    owner = Owner(Path("eval/results/learning_proof3.owner.json"))
    with owner:                                   # prints the address once; it stays the same
        owner.answer_all(1, waiting_words)        # shows them, and waits as long as it takes

The page is only on this computer (127.0.0.1). It shows what the paper of each word says (``asking.py``) and
nothing else: not how many words are false, not what the crowd file says, not whether a word was seen before.
The cards stand in the order of a hash. A reason is optional; the results call the person "the owner".

**Every click is in a file before the page says so.** After a reload, a crash or a restart the answers are
there again, and a month that was sent is not asked again.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Condition, Thread
from typing import Any

from agentic_reporting.learning.approvals import Waiting
from eval.learning_people import Answer
from eval.learning_tape import write_whole

PAGE = Path(__file__).with_name("learning_owner_page.html")
HOST, PORT = "127.0.0.1", 8765
MAX_BODY, MAX_WHY = 10_000, 500
NO_REASON = "no reason given"
GOODBYE_SECONDS = 90.0             # so long the last word stays reachable for the open page: a browser lets
                                   # a page in the background look only once a minute


class Refused(ValueError):
    """The page asked for something that cannot be done now."""


def in_page_order(words: list[Waiting]) -> list[Waiting]:
    """An order that says nothing: neither the crowd's, nor the alphabet's."""
    return sorted(words, key=lambda word: hashlib.sha256(word.id.encode()).hexdigest())


@dataclass
class Owner:
    """``file``: where the answers are kept. ``go_on``: use the ones in it. ``port``: the page's."""

    file: Path
    go_on: bool = False
    port: int = PORT
    goodbye_seconds: float = GOODBYE_SECONDS
    name: str = "the owner"

    def __post_init__(self) -> None:
        kept = self.go_on and self.file.exists()
        self.rounds: list[dict[str, Any]] = json.loads(self.file.read_text("utf-8")) if kept else []
        self.phase, self.month = "playing", len(self.rounds)
        self.cards: list[Waiting] = []
        self.token = secrets.token_urlsafe(16)
        self.changed, self.last_seen = Condition(), ""
        self.server: ThreadingHTTPServer | None = None

    # --- the evaluation's side -------------------------------------------------------------------
    def __enter__(self) -> Owner:
        try:
            self.server = _Server((HOST, self.port), _handler_for(self))
        except OSError:
            raise SystemExit(f"not started: port {self.port} is in use, choose another with --port") from None
        self.port = self.server.server_address[1]
        Thread(target=self.server.serve_forever, daemon=True).start()
        print(f"The page for the owner: {self.address}", flush=True)
        return self

    def __exit__(self, *_: object) -> None:
        """Leave the last word on the page: the open page fetches it within seconds."""
        if self.phase not in ("finished", "stopped"):
            self.end("stopped")
        with self.changed:
            self.changed.wait_for(lambda: self.last_seen == self.phase, timeout=self.goodbye_seconds)
        assert self.server is not None
        self.server.shutdown()
        self.server.server_close()

    @property
    def address(self) -> str:
        return f"http://{HOST}:{self.port}/"

    def end(self, phase: str) -> None:
        """"finished" or "stopped". The page says no more than that."""
        with self.changed:
            self.phase, self.cards = phase, []

    def answer_all(self, month: int, words: list[Waiting]) -> dict[str, Answer]:
        """The owner's answer for each id. No time limit."""
        cards = in_page_order(words)
        with self.changed:
            kept = self._round(month)
            if kept["sent"] is None or set(kept["answers"]) != {word.id for word in words}:
                kept["sent"] = None
                self.phase, self.month, self.cards = "asking", month, cards
                while kept["sent"] is None:
                    self.changed.wait(timeout=1.0)      # short waits: Ctrl+C must work on Windows
                self.phase, self.cards = "playing", []
            return {entry: Answer(said["yes"], said["why"].strip() or NO_REASON)
                    for entry, said in kept["answers"].items()}

    def times(self) -> list[dict[str, Any]]:
        """For each month: how many words, and the seconds from the first look to sending, breaks included."""
        return [{"month": one["month"], "words": len(one["answers"]),
                 "seconds": round(one["sent"] - one["first_shown"], 1)} for one in self.rounds if one["sent"]]

    # --- the page's side -------------------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        with self.changed:
            self.last_seen = self.phase
            self.changed.notify_all()
            if self.phase != "asking":
                return {"phase": self.phase, "month": self.month, "cards": [], "token": self.token}
            kept = self._round(self.month)
            if kept["first_shown"] is None:
                kept["first_shown"] = time.time()
                self._save()
            cards = [{"id": word.id, "paper": word.paper, "answer": kept["answers"].get(word.id)}
                     for word in self.cards]
            return {"phase": "asking", "month": self.month, "cards": cards, "token": self.token}

    def keep(self, said: dict[str, Any]) -> None:
        """One click or one reason, in the file when this returns."""
        with self.changed:
            if self.phase != "asking" or said.get("id") not in {word.id for word in self.cards}:
                raise Refused("this word is not asked about now")
            yes, why = said.get("yes"), said.get("why", "")
            if not isinstance(yes, bool | None) or not isinstance(why, str):
                raise Refused("an answer is yes or no, with a text as its reason")
            self._round(self.month)["answers"][said["id"]] = {"yes": yes, "why": why[:MAX_WHY]}
            self._save()

    def send(self) -> None:
        with self.changed:
            kept = self._round(self.month)
            ids = {word.id for word in self.cards}
            if self.phase != "asking" or any((kept["answers"].get(entry) or {}).get("yes") is None
                                             for entry in ids):
                raise Refused("some words have no answer yet")
            kept["answers"] = {entry: said for entry, said in kept["answers"].items() if entry in ids}
            kept["sent"] = time.time()
            self._save()
            self.phase = "playing"
            self.changed.notify_all()

    def _round(self, month: int) -> dict[str, Any]:
        found = next((one for one in self.rounds if one["month"] == month), None)
        if found is None:
            found = {"month": month, "first_shown": None, "sent": None, "answers": {}}
            self.rounds.append(found)
        return found

    def _save(self) -> None:
        write_whole(self.file, json.dumps(self.rounds, indent=1, ensure_ascii=False) + "\n")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"      # on Windows this would let two programs share the port


def _handler_for(owner: Owner) -> type[BaseHTTPRequestHandler]:
    return type("OwnerPage", (_Page,), {"owner": owner})


class _Page(BaseHTTPRequestHandler):
    owner: Owner

    def log_message(self, *_: object) -> None:
        """No line on the console for each request."""

    def _reply(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _tell(self, status: int, **body: Any) -> None:
        self._reply(status, json.dumps(body, ensure_ascii=False).encode("utf-8"))

    def _is_for_us(self) -> bool:
        """Another web page, open in the same browser, must not read or answer."""
        return self.headers.get("Host") == f"{HOST}:{self.owner.port}"

    def do_GET(self) -> None:  # noqa: N802  the name http.server asks for
        if not self._is_for_us():
            self._tell(403, error="not this address")
        elif self.path == "/":
            self._reply(200, PAGE.read_bytes(), "text/html")
        elif self.path == "/state":
            self._tell(200, **self.owner.state())
        else:
            self._tell(404, error="nothing here")

    def do_POST(self) -> None:  # noqa: N802  the name http.server asks for
        if not self._is_for_us() or self.headers.get("X-Token") != self.owner.token:
            self._tell(403, error="load the page again")
            return
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                raise Refused("too long")
            said = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(said, dict):
                raise Refused("not an answer")
            if self.path == "/answer":
                self.owner.keep(said)
            elif self.path == "/send":
                self.owner.send()
            else:
                raise Refused("nothing here")
        except ValueError as error:            # Refused, or no JSON
            self._tell(409, error=str(error))
            return
        self._tell(200, kept=True)
