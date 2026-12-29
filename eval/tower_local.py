"""The control tower on this computer, from the replay button to the ticket. No AWS, no paid model, $0.

    python -m eval.tower_local                  # then open http://127.0.0.1:8080
    curl -H "authorization: Bearer <the token it prints>" http://127.0.0.1:8080/api/tower/approvals

The web service, its routes and the function behind every step run as they do in AWS, and AWS runs the same
state machine file (``infra/modules/app/tower.asl.json.tftpl``). ``without_aws`` replaces what is not here:

* Step Functions: ``MachineHere`` walks the file on one thread, one run after another;
* S3: the forecast store is a file that the real pipeline has just made (about 30 seconds);
* the other team: the demand agent answers in this process, over its own wire format;
* Cognito: ``Sign in`` on the page makes you the approver "local-approver", with a key made on this computer.

The page is ``web/dist`` (``npm ci`` and ``npm run build`` in ``web/``). The model is the offline fake one, so
code writes the texts. Only the control tower is set up here: the chats and reports of a signed-in person are
not. Everything is in memory: it is gone when the process ends.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse, Response

from agentic_reporting.api import cloud_api, service
from agentic_reporting.core import demand_review
from agentic_reporting.core.step_functions import StepFunctions
from agentic_reporting.core.store import open_from_env
from agentic_reporting.core.tokens import TokenVerifier
from agentic_reporting.workflows.tower import handler, runs
from demand_agent.devkeys import DevKeys
from eval.demand_sample import Sample, sample
from eval.state_machine import StateMachine
from eval.tower_world import WEB_CLIENT, Tokens, demand_agent_here, machine_definition

ROOT = Path(__file__).resolve().parents[1]
DB, PAGE = ROOT / "samples" / "adventureworks.sqlite", ROOT / "web" / "dist"
APPROVER = "local-approver"


class MachineHere(StateMachine):
    """The Step Functions client of this process: it also runs what it is asked to start."""

    def __init__(self) -> None:
        super().__init__(machine_definition(), invoke=lambda payload: handler.handler(payload))
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tower-run")

    def start_execution(self, **call: Any) -> dict[str, Any]:
        """Start one execution, as AWS does: a name that ran already starts nothing."""
        is_new = call["name"] not in self.executions
        started = super().start_execution(**call)
        if is_new:
            self._worker.submit(self.run, call["name"])
        return started

    def wait(self) -> None:
        """Until every run has ended, also the ones that a run started."""
        while any(run.status == "RUNNING" for run in list(self.executions.values())):
            self._worker.submit(lambda: None).result()


class ForecastFile:
    """The forecast store as a file on this computer, with the two calls of ``StoreCache``."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def current(self) -> Path:
        """The file."""
        return self.path

    def status(self) -> dict[str, Any]:
        """What the health route shows."""
        return {"source": "a file on this computer", "have_copy": True}


def settings(folder: Path) -> dict[str, str]:
    """The environment of the service: the fake model, memory for the state, files in ``folder``."""
    return {"DEMO_ENABLED": "true", "LLM_PROVIDER": "fake", "EMBEDDER": "fake", "DEMO_WORKDIR": str(folder),
            "STATE_STORE": "memory://", "BLOB_STORE": f"file:///{(folder / 'blobs').as_posix()}",
            runs.MACHINE_VARIABLE: "the state machine in this process"}


@contextmanager
def without_aws(made: Sample, keys: DevKeys, environment: Mapping[str, str]) -> Iterator[MachineHere]:
    """Everything that is AWS's or another team's, in this process; the rest of the product is as it is."""
    machine = MachineHere()
    with mock.patch.dict(os.environ, environment):
        reviews = demand_agent_here(made, DB, Tokens(keys), open_from_env())
        forecasts = ForecastFile(made.store)
        with (mock.patch.object(StepFunctions, "client", machine),
              mock.patch.object(cloud_api, "forecast_store_from_env", lambda local="": forecasts),
              mock.patch.object(demand_review, "from_env", lambda: reviews)):
            yield machine


def web_service(keys: DevKeys) -> FastAPI:
    """The real service. It accepts the tokens that ``keys`` signs."""
    return service.create_app(verifier=TokenVerifier(keys.issuer, WEB_CLIENT, key_for=keys.key_for))


def approver_token(keys: DevKeys) -> str:
    """One hour as the approver."""
    return keys.user_token(WEB_CLIENT, sub=APPROVER, groups=["approver", "demand-planner"])


def add_page(api: FastAPI, keys: DevKeys, address: str) -> None:
    """Serve the built page, and the two addresses of a sign-in that asks for no password."""
    auth = {"domain": address, "client_id": WEB_CLIENT, "scope": "email"}
    api.add_api_route("/config.json", lambda: {"env": "local", "auth": auth})
    api.add_api_route("/oauth2/authorize", _signed_in, response_class=RedirectResponse)
    api.add_api_route("/oauth2/token", lambda: {"access_token": approver_token(keys), "token_type": "Bearer",
                                                "expires_in": 3600}, methods=["POST"])
    api.add_api_route("/{path:path}", _page, response_class=FileResponse)


def _signed_in(redirect_uri: str, state: str) -> RedirectResponse:
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': 'local', 'state': state})}")


def _page(path: str) -> Response:
    """A file of the page, or the page itself for one of its own addresses, such as ``/cases/C-...``."""
    file = (PAGE / path).resolve()
    if not (file.is_relative_to(PAGE) and file.is_file()):
        file = PAGE / "index.html"
    return FileResponse(file) if file.is_file() else Response("The page is not built.", status_code=404)


def main(argv: list[str] | None = None) -> int:
    """Start the service and print how to sign in without the page."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--port", type=int, default=8080)
    port = parser.parse_args(argv).port
    if not DB.is_file():
        print(f"{DB} is missing; run python samples/load_adventureworks.py")
        return 1
    import uvicorn
    keys, address = DevKeys(), f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
            without_aws(sample(DB), keys, settings(Path(folder))):
        api = web_service(keys)
        add_page(api, keys, address)
        print(f"The control tower is at {address}\nAn approver's token, for curl:", flush=True)
        print(approver_token(keys), flush=True)
        uvicorn.run(api, host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
