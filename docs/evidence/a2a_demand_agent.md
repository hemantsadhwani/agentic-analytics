# Evidence: the demand-planning agent over A2A, measured (16 Dec 2026)

The measurements behind [ADR-0036](../adr/0036-demand-planning-agent-over-a2a.md). The list of
proofs was written in the ADR before any run. This page says what each one showed, how to run
it again, and what is not proved yet.

Everything here ran on a laptop, before the first deploy. Nothing on this page is a claim
about the deployed agent; the last section lists what the first deploy must still show.

## What ran

| Item | Value |
|---|---|
| Agent code | `demand_agent/`, the working tree that became this release's commits (the results file records `a68b547`, the commit it was built on) |
| A2A | Specification 1.0 (1.0.1 patch). Official Python SDK `a2a-sdk` 1.4.1 on the agent's side; plain HTTP+JSON on the caller's |
| Forecast store | A copy of the production store (sha256 `62450f5b…8a99ed`): champion `auto_arima`, 45 series, 180 one-month-ahead records over June to September 2013 |
| Sales history | `samples/adventureworks.sqlite` (the pinned AdventureWorks load). Its panel hashes to the value stored with the production forecast run, so integrity check 1 passes on real data |
| Note model | Gemma 3 12B (`google.gemma-3-12b-it`), Bedrock, ap-south-1. DeepSeek V3.2 for the comparison |
| Sign-in in these runs | Tokens signed with a local key, with Cognito's claims, checked by the same verifier the cloud uses. Real Cognito is proved only on dev |
| Task table in these runs | SQLite, and DynamoDB through `moto` in the store's own tests. Real DynamoDB is proved only on dev |
| Cost of all real runs | Under $0.03 |

## 1. The official conformance kit

`a2aproject/a2a-tck` at commit `5e6f37c`, run with `--media-type-spec-version=1.0.1`. The kit
drives a server by message-id prefixes and wants the final state inside one call. It cannot
send sign-in headers. So it ran against two local servers, and both reports are kept.

| Run | Server | Passed | Failed | Skipped |
|---|---|---|---|---|
| A | `python -m demand_agent.conformance`: our card, routes, request handler, store and serialisation, with the kit's own test behaviours and a fixed identity in place of the door | 133 | 0 | 130 |
| B | `python -m demand_agent.conformance --real-skill`: the real executor, request handler, rules and worker; only the door is replaced | 99 | 10 | 154 |

By requirement level (the kit's own report):

| Run | MUST | SHOULD | MAY |
|---|---|---|---|
| A | 60 passed, 0 failed, 31 skipped | 9 passed, 0 failed, 1 skipped | 3 passed, 1 skipped |
| B | 51 passed, 2 failed, 38 skipped | 5 passed, 0 failed, 5 skipped | 2 passed, 2 skipped |

- **The skips** are gRPC, streaming and push notifications. The card says the agent offers none of them.
- **Run B's ten failures are two requirements, and one cause.** The kit sends `tck-artifact-text`, `tck-artifact-file`, `tck-artifact-file-url`, `tck-artifact-data` and `tck-message-response` and expects that artifact or message back. The real skill takes one typed request, a forecast review, and refuses anything else. That refusal is the design.
- **The kit's percentage** (79.1% for run A) counts skipped and manual requirements as not met. The table above gives the counts instead.
- **What the kit found.** In its first run against the real skill it failed `DM-SERIAL-001`: our typed parts had snake_case keys (`review_id`). The wire is camelCase now (`reviewId`), converted in one place on each side. That check passes.
- Reports: [`a2a_conformance/run_a_kit_behaviours.json`](a2a_conformance/run_a_kit_behaviours.json), [`a2a_conformance/run_b_real_skill.json`](a2a_conformance/run_b_real_skill.json).

## 2. A client we did not write

`tests/test_demand_sdk_client.py`. The SDK's `ClientFactory` reads the public card, picks a
binding from it, and opens, reads and signs one review. It gets nothing from us but the two
tokens and the typed parts. It passes in both bindings the card offers: JSON-RPC and HTTP+JSON.

## 3. The two sides joined

`tests/test_demand_interop.py`. One process, nothing faked between the agents:

```
the sales assistant's FastAPI routes → its plain-HTTP client → the agent's Lambda entry
(one function-URL event per call) → the door → the A2A SDK → the executor and the task store
→ the real worker (the pipeline's backtest, the offline note writer)
```

| Test | What it shows |
|---|---|
| A review from the question to the signature | Submitted at once, one hand-off with the caller's trace id, verdict "watch" for total units in June 2013, the requester's signature refused (`four_eyes`), a non-planner refused (`not_a_planner`), a second planner signs, a second decision gets "finished" |
| A month inside the band | Accepted at the door, refused later by the worker from its own record, and the month can be asked again |
| An unknown series | Refused by the worker |
| A second caller | Pointed to the review that is already open; no second worker starts |
| A review whose worker never ran | Failed on the next read after 15 minutes; the month is free; the late worker writes nothing |
| The card | The card the client pins is the card the agent serves |

The same test checks that one trace id selects the lines of the sales assistant, the front
door and the worker, and that no token appears in any log line or in the stored task.

## 4. The contract set

`python -m eval.demand_agent_eval`. 232 cases, each through the real app over HTTP. The
expected outcome of every data case comes from SQL on the store, not from the agent's code.
Labels are set by code: right, wrong outcome, wrong number, leaked.

| Kind | Cases | Right |
|---|---|---|
| Every series-month in the store | 180 | 180 |
| Door rules (tokens, scopes, both bindings) | 34 | 34 |
| Malformed requests | 8 | 8 |
| Sign-off rules | 7 | 7 |
| Duplicates | 2 | 2 |
| Daily cap | 1 | 1 |
| **All** | **232** | **232** |

Wrong outcome 0. Wrong number 0. Leaked 0.

Of the 180 series-months, the agent accepted 14 and refused 166 from its own data: 142 inside
the band, 24 on series too short for any model. One of those 24 was also outside the band; the
agent refuses it as too short, and says so.

- Real run: `eval/results/demand_agent_eval_2026-12-16.json` (production store copy, real note model, every accepted review re-tested in full).
- The committed case file was built from a store that the pipeline writes locally from the same data. For the real run the eval derived the 180 data cases again from the production store, with the same SQL. The results file records this (`store_matches_case_file: false`). Both stores give the same split: 14, 142, 24.
- The same set runs offline in CI on both Python versions (`--fake`: an offline note writer and one backtest reused), also 232 of 232.

## 5. Real reviews

From the real run above, the 14 accepted reviews:

| Measure | Value |
|---|---|
| Verdicts | 7 watch, 6 raise at the next model review, 1 keep |
| Note written by the model and passed by the code check | 14 of 14, each on the first try |
| Model calls | 14 (one per review) |
| Note cost | $0.00137 for all 14, about $0.0001 a review |
| Time per review | median 23.9 s, 95th percentile 24.8 s (laptop; almost all of it is one model family's backtest) |
| Front door's answer to "open a review" | about 20 ms over local HTTP |

One review was also driven over real HTTP against `python -m demand_agent` (uvicorn), with
the sales assistant's own client: total units, June 2013. Forecast 11,505, actual 9,662,
outside the 80% band of 10,784 to 20,197. A miss of 19.1%, 3.7 times the champion's typical
miss of 5.2%. No other model beats the champion on this series. Verdict: watch this series.
The figures equal the production store's record and the prototype table made before the build.

## 6. Picking the note model

Both models wrote the note for all 14 reviews, twice: before and after one prompt change.

| | Gemma 3 12B | DeepSeek V3.2 |
|---|---|---|
| First prompt: passed the code check | 14 of 14 (13 on the first try, 1 after the repair) | 14 of 14, first try |
| First prompt: reading the notes | True, but they repeated field names ("the times typical value is 2.2") | Clear. One note said the champion "performed within the 80% band" about a miss outside it |
| Final prompt: passed the code check | 14 of 14, first try | 14 of 14, first try |
| Final prompt: reading the notes | Clear | Clear |
| Cost for 14 notes | $0.00137 | $0.01184 |

- **Two changes came out of the first run.** The prompt now says what to tell and in which order. The code check now refuses any note that says the actual was within or inside the band: every number in such a note can be true, so only that rule catches it.
- **Decision.** Same pass rate and the same clarity; Gemma costs about nine times less. Gemma is the default (`DEMAND_MODEL`).
- **Limit of this comparison.** "Clear" is one reader's judgement of 28 notes, not a score. The code check is the measured part.

## 7. What the code review changed

The first build passed its own tests. Reading it against the SDK's source, and joining the
two sides, found these. Each has a test.

| Hole | Fix | Test |
|---|---|---|
| A sign-off was two writes; a function frozen between them left a review signed but not finished | One conditional write in the request handler; the executor never runs for a sign-off | `tests/test_demand_executor.py`, `tests/test_demand_store.py` (the refused second write on both tables; eight signers at once, one winner, on SQLite and on a real DynamoDB table) |
| A worker stopped by its time limit left the review "working" and blocked the month | A review with no write for 15 minutes fails on the next read | `tests/test_demand_store.py`, `tests/test_demand_interop.py` |
| A daily cap of 0 let one review in on DynamoDB | Refused before the write | `tests/test_demand_store.py` |
| Two reviews opened in the same instant could collide on the day counter | A transaction conflict is tried again | `tests/test_demand_store.py` |
| The two sides named the trace id differently in their logs | Both write `trace_id` and `task_id` | `tests/test_demand_interop.py` |
| Typed parts had snake_case keys | camelCase on the wire | `tests/test_demand_review_contract.py`, conformance run B |
| A percent-encoded path was not decoded in the Lambda entry | Decoded as a web server does; an encoded slash matches no route | `tests/test_demand_lambda.py` |
| A non-text task id or method made the door fail with a 500 | A plain 400 | `tests/test_demand_door.py` |

## Not proved here

- **Real Cognito.** The machine sign-in (client credentials) on the user pool's Lite tier, and real key fetching by the verifier. Local runs sign tokens with a local key.
- **Real DynamoDB.** Conditional writes and transactions ran against `moto`, an in-process stand-in. `moto` is not atomic under threads: on the first CI run, two of eight signers won there. DynamoDB itself makes a conditional write atomic. So the eight-signer race runs on SQLite, and on a real table when `DEMAND_TEST_TABLE` names one.
- **The deployed image on Python 3.12 and arm64.** CI runs the tests on 3.12; the image itself is proved by the smoke test on dev.
- **Time per review on Lambda.** The 24 seconds are a laptop's.
- **One log query across the deployed log groups.** The query is in the [runbook](../runbooks/demand_agent.md), section 4.
- **A second product calling the agent.** The sales assistant is the only caller we operate. The SDK client and the kit stand in for "another team's agent".

## Run it again

```bash
pip install -e ".[dev,forecast,mcp,api,a2a]" && python samples/load_adventureworks.py
pytest -q tests/test_demand_*.py                      # every demand test, offline
python -m eval.demand_agent_eval --fake                # the contract set, offline, $0
python -m demand_agent.conformance --port 8765         # then the kit: pytest tests/compatibility/ --sut-host=http://127.0.0.1:8765
python -m demand_agent --db samples/adventureworks.sqlite --store forecasting/out/forecast_store.sqlite --dev-key-out key.json
```

A real-model run needs AWS credentials with Bedrock access in ap-south-1:

```bash
python -m eval.demand_agent_eval --provider bedrock-converse --model google.gemma-3-12b-it \
  --store <forecast_store.sqlite> --db samples/adventureworks.sqlite --max-usd 0.05
```
