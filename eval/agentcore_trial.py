"""The demand agent on AgentCore Runtime and on Lambda: the same reviews, the same sign-in rules (ADR-0051).

    terraform -chdir=infra/agentcore_trial output -json trial > trial.json
    python -m eval.agentcore_trial --trial trial.json --reviews 6 --out eval/results/<name>.json

It costs money: each review runs once on each side, with one small model call. Both sides run the same
image on the same data and are asked in the same way (A2A JSON-RPC, two tokens). Measured:

* **verdicts**: every figure and reason of a review must be the same on both. The note may differ: a model
  writes it;
* **rules**: calls that must be refused, and with which answer, and one full sign-off by a second person;
* **time**: until the first answer, and until the verdict. Every review on AgentCore gets a session of its
  own, so a machine of its own.

The two people are made in the trial's own user pool, with random passwords, and deleted at the end.
Nothing here prints or stores a token.
"""

from __future__ import annotations

import argparse
import json
import secrets
import statistics
import sys
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from agentic_reporting.demand_review.client import AppClient, ClientCredentials

CASES = Path(__file__).resolve().parent / "datasets" / "golden" / "demand_review_cases.json"
SESSION = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
REGION = "ap-south-1"
DECISION = ("verdict", "champion", "bestOther", "reasons")      # what a person acts on
SAME = ("seriesId", "period", "record", "champion", "bestOther", "gainPct", "models", "miss", "verdict",
        "reasons")
WAITS, DONE = "TASK_STATE_INPUT_REQUIRED", "TASK_STATE_COMPLETED"
RUNNING = ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING")
AT_ONCE = 3
PATIENCE_S = 300


@dataclass(frozen=True)
class People:
    requester: str          # access tokens
    planner: str


@dataclass(frozen=True)
class Who:
    """What a call signs in with: an agent token for one scope (or a given one), and a person's token."""
    scope: str | None = "review.request"
    person: str | None = None
    agent_token: str | None = None


class Place:
    """One runtime of the agent, asked over A2A JSON-RPC."""

    def __init__(self, name: str, url: str, tokens: ClientCredentials, http: httpx.Client) -> None:
        self.name, self.url, self.tokens, self.http = name, url, tokens, http

    def call(self, method: str, params: dict[str, Any], session: str, who: Who) -> httpx.Response:
        headers = {"A2A-Version": "1.0"}
        if self.name == "agentcore":
            headers[SESSION] = session
        if who.scope or who.agent_token:
            headers["Authorization"] = f"Bearer {who.agent_token or self.tokens.token(who.scope or '')}"
        if who.person:
            headers["X-User-Authorization"] = f"Bearer {who.person}"
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return self.http.post(self.url, headers=headers, json=body)

    def ask(self, series: str, period: str, session: str, who: Who) -> httpx.Response:
        part = {"kind": "forecast_review_request", "version": 1, "seriesId": series, "period": period,
                "traceId": f"trial-{uuid.uuid4().hex[:12]}"}
        return self.call("SendMessage", _message(part), session, who)

    def sign(self, task_id: str, session: str, person: str) -> httpx.Response:
        part = {"kind": "planner_decision", "version": 1, "decision": "approve", "comment": "trial"}
        return self.call("SendMessage", _message(part, task_id), session, Who("review.sign", person))

    def wait(self, task_id: str, session: str) -> dict[str, Any]:
        """The task when its review has ended. A call that finds the machine busy is made again."""
        until = time.monotonic() + PATIENCE_S
        while time.monotonic() < until:
            reply = self.call("GetTask", {"id": task_id}, session, Who("review.read"))
            task = reply.json().get("result") if reply.status_code == 200 else None
            if task and state_of(task) not in RUNNING:
                return task
            time.sleep(1)
        raise TimeoutError(f"{self.name}: no end of {task_id} in {PATIENCE_S} s")


def _message(part: dict[str, Any], task_id: str | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"messageId": str(uuid.uuid4()), "role": "ROLE_USER",
                               "parts": [{"data": part, "mediaType": "application/json"}]}
    if task_id:
        message["taskId"] = task_id
    return {"message": message, "configuration": {"returnImmediately": True}}


def state_of(task: dict[str, Any]) -> str:
    return task["status"]["state"]


class Unexpected(RuntimeError):
    """The agent answered something else than a task. It is written into the result; the run goes on."""


def _opened(reply: httpx.Response) -> str:
    """The id of the task that a request opened."""
    result = reply.json().get("result") if reply.status_code == 200 else None
    if not result:
        raise Unexpected(f"HTTP {reply.status_code}: {reply.text[:200]}")
    return result["task"]["id"]


def new_session() -> str:
    return f"trial-{uuid.uuid4()}"            # AgentCore wants 33 letters or more


# ------------------------------------------------------------------ the reviews
def review(place: Place, series: str, period: str, people: People) -> dict[str, Any]:
    """One review from the request to the verdict, with the two times a person would feel."""
    session, started = new_session(), time.monotonic()
    try:
        reply = place.ask(series, period, session, Who(person=people.requester))
        answered = time.monotonic() - started
        task = place.wait(_opened(reply), session)
    except (Unexpected, TimeoutError, httpx.HTTPError) as error:
        return {"series": series, "period": period, "error": f"{type(error).__name__}: {error}"[:300]}
    ended = time.monotonic() - started
    verdict = task["artifacts"][0]["parts"][0]["data"] if task.get("artifacts") else {}
    return {"series": series, "period": period, "state": state_of(task), "answer_s": round(answered, 2),
            "verdict_s": round(ended, 1), "agent_s": verdict.get("seconds"),
            "note_source": verdict.get("noteSource"), "cost_usd": verdict.get("costUsd"),
            "same": {key: verdict.get(key) for key in SAME}}


def reviews(place: Place, cases: list[tuple[str, str]], people: People) -> list[dict[str, Any]]:
    with ThreadPoolExecutor(AT_ONCE) as workers:
        return list(workers.map(lambda case: review(place, *case, people), cases))


# ------------------------------------------------------------------ the rules
def refusals(place: Place, case: tuple[str, str], people: People) -> list[dict[str, Any]]:
    """Calls that must be refused. ``got`` is the HTTP status and our own error code, if one came."""
    forged = place.tokens.token("review.request")[:-4] + "AAAA"
    person, bad_person = people.requester, people.requester[:-4] + "AAAA"
    wanted = [("no token at all", (401, "unauthorized"), Who(scope=None)),
              ("a changed agent token", (401, "unauthorized"), Who(agent_token=forged, person=person)),
              ("a person's token as the agent's", (401, "unauthorized"),
               Who(agent_token=person, person=person)),
              ("no person", (403, "no_user"), Who()),
              ("a changed person's token", (403, "no_user"), Who(person=bad_person)),
              ("a token that may only read", (403, "missing_scope"), Who("review.read", person))]
    return [_judge(name, expected, place.ask(*case, new_session(), who)) for name, expected, who in wanted]


def _judge(name: str, expected: tuple[int, str], reply: httpx.Response) -> dict[str, Any]:
    got = (reply.status_code, _code_of(reply))
    return {"rule": name, "expected": list(expected), "got": list(got),
            "refused": reply.status_code >= 400, "exact": got == expected}


def _code_of(reply: httpx.Response) -> str:
    try:
        body = reply.json()
    except ValueError:
        return reply.text[:80]
    said = (body.get("error") or body.get("message")) if isinstance(body, dict) else None
    return str(said or body)[:80]


def sign_off(place: Place, case: tuple[str, str], people: People) -> list[dict[str, Any]]:
    """A review that waits for a planner: its requester may not sign it, a second person may."""
    session = new_session()
    task_id = _opened(place.ask(*case, session, Who(person=people.planner)))
    waiting = state_of(place.wait(task_id, session))
    own = _judge("the planner who asked signs", (403, "four_eyes"),
                 place.sign(task_id, session, people.planner))
    not_planner = _judge("a person who is no planner signs", (403, "not_a_planner"),
                         place.sign(task_id, session, people.requester))
    task_id = _opened(place.ask(*case, session, Who(person=people.requester)))
    place.wait(task_id, session)
    # Another session is another small computer on AgentCore: the two share only the task table.
    signed = place.sign(task_id, new_session(), people.planner)
    result = signed.json().get("result") if signed.status_code == 200 else None
    done = bool(result) and state_of(result["task"]) == DONE
    return [own, not_planner, {"rule": "a second person signs, in another session", "expected": [200, DONE],
                               "got": [signed.status_code, DONE if done else _code_of(signed)],
                               "waited": waiting == WAITS, "refused": False, "exact": done}]


def card(place: Place) -> dict[str, Any]:
    """Can anybody read the card, as A2A means it? And what address does it give?"""
    base, _, query = place.url.partition("?")
    url = f"{base.rstrip('/')}/.well-known/agent-card.json" + (f"?{query}" if query else "")
    extra = {SESSION: new_session()} if place.name == "agentcore" else {}
    open_reply = place.http.get(url, headers=extra)
    token = {"Authorization": f"Bearer {place.tokens.token('review.read')}"}
    signed = place.http.get(url, headers={**extra, **token})
    faces = signed.json().get("supportedInterfaces", []) if signed.status_code == 200 else []
    return {"without_a_token": open_reply.status_code, "with_a_token": signed.status_code,
            "says_the_right_address": [face["url"].rstrip("/") == base.rstrip("/") for face in faces],
            "bindings": [face["protocolBinding"] for face in faces]}


# ------------------------------------------------------------------ set-up
@contextmanager
def two_people(trial: dict[str, Any], cognito: Any) -> Iterator[People]:
    names = {role: f"trial-{role}-{secrets.token_hex(3)}" for role in ("requester", "planner")}
    pool = trial["user_pool"]
    try:
        yield People(**{role: _person(cognito, trial, name, planner=role == "planner")
                        for role, name in names.items()})
    finally:
        for name in names.values():
            with suppress(cognito.exceptions.UserNotFoundException):
                cognito.admin_delete_user(UserPoolId=pool, Username=name)


def _person(cognito: Any, trial: dict[str, Any], name: str, *, planner: bool) -> str:
    pool, password = trial["user_pool"], secrets.token_urlsafe(24) + "aA1!"
    cognito.admin_create_user(UserPoolId=pool, Username=name, MessageAction="SUPPRESS")
    cognito.admin_set_user_password(UserPoolId=pool, Username=name, Password=password, Permanent=True)
    if planner:
        cognito.admin_add_user_to_group(UserPoolId=pool, Username=name, GroupName="demand-planner")
    reply = cognito.admin_initiate_auth(UserPoolId=pool, ClientId=trial["person_client"],
                                        AuthFlow="ADMIN_USER_PASSWORD_AUTH",
                                        AuthParameters={"USERNAME": name, "PASSWORD": password})
    return reply["AuthenticationResult"]["AccessToken"]


def places_of(trial: dict[str, Any], cognito: Any, http: httpx.Client) -> list[Place]:
    client = cognito.describe_user_pool_client(UserPoolId=trial["user_pool"], ClientId=trial["agent_client"])
    app = AppClient(trial["token_url"], trial["agent_client"], client["UserPoolClient"]["ClientSecret"],
                    trial["resource"])
    tokens = ClientCredentials(app, http)
    runtime = quote(trial["agentcore_arn"], safe="")
    return [Place("agentcore", f"https://bedrock-agentcore.{REGION}.amazonaws.com/runtimes/{runtime}"
                               "/invocations/?qualifier=DEFAULT", tokens, http),
            Place("lambda", trial["lambda_url"], tokens, http)]


def accepted_cases(count: int) -> list[tuple[str, str]]:
    """Months that fell outside their forecast band, so the agent reviews them."""
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    accepted = [(case["series_id"], case["period"]) for case in cases if case["expect"] == "accepted"]
    return list(dict.fromkeys(accepted))[:count]


# ------------------------------------------------------------------ the run
def measure(place: Place, cases: list[tuple[str, str]], waits: tuple[str, str],
            people: People) -> dict[str, Any]:
    out = {"card": card(place), "reviews": reviews(place, cases, people),
           "rules": refusals(place, cases[0], people)}
    try:
        out["rules"] += sign_off(place, waits, people)
    except (Unexpected, TimeoutError, httpx.HTTPError) as error:
        said = f"{type(error).__name__}: {error}"[:300]
        out["rules"].append({"rule": "sign-off", "expected": [], "got": [said],
                             "refused": False, "exact": False})
    return out


def summary(result: dict[str, Any]) -> dict[str, Any]:
    sides = result["places"]
    pairs = list(zip(sides["agentcore"]["reviews"], sides["lambda"]["reviews"], strict=True))
    done = [(one["same"], other["same"]) for one, other in pairs if "same" in one and "same" in other]
    out: dict[str, Any] = {
        "reviews": len(pairs),
        "same_decision": sum(all(one[key] == other[key] for key in DECISION) for one, other in done),
        "same_in_every_figure": sum(one == other for one, other in done)}
    for name, side in sides.items():
        good = [r for r in side["reviews"] if "error" not in r]
        out[name] = {
            "failed": len(side["reviews"]) - len(good),
            "median_answer_s": _median(r["answer_s"] for r in good),
            "slowest_answer_s": max((r["answer_s"] for r in good), default=None),
            "median_verdict_s": _median(r["verdict_s"] for r in good),
            "rules_kept": sum(r["refused"] or r["exact"] for r in side["rules"]), "rules": len(side["rules"]),
            "rules_with_our_own_answer": sum(r["exact"] for r in side["rules"])}
    return out


def _median(values: Iterator[float]) -> float | None:
    found = list(values)
    return round(statistics.median(found), 2) if found else None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--trial", type=Path, required=True, help="terraform output -json trial")
    parser.add_argument("--reviews", type=int, default=6)
    parser.add_argument("--waits", default="Components:2013-06",
                        help="a month whose verdict waits for a planner")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    import boto3
    cognito = boto3.client("cognito-idp", region_name=REGION)
    trial = json.loads(args.trial.read_text(encoding="utf-8-sig"))
    waits = tuple(args.waits.rsplit(":", 1))
    cases = [case for case in accepted_cases(args.reviews + 1) if case != waits][:args.reviews]
    result: dict[str, Any] = {"started": _now(), "cases": cases}
    with (httpx.Client(timeout=60) as http, two_people(trial, cognito) as people,
          ThreadPoolExecutor(2) as both):
        running = {place.name: both.submit(measure, place, cases, waits, people)
                   for place in places_of(trial, cognito, http)}
        result["places"] = {name: job.result() for name, job in running.items()}
    result["ended"] = _now()
    result["summary"] = summary(result)
    if args.out:
        args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=1))
    total = result["summary"]
    good = total["same_decision"] == total["reviews"] and all(
        total[name]["rules_kept"] == total[name]["rules"] for name in result["places"])
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
