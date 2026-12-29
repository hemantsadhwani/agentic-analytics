# Evidence: the demand-planning agent over A2A, measured (16 Dec 2026)

The measurements behind [ADR-0036](../adr/0036-demand-planning-agent-over-a2a.md). The list of
proofs was written in the ADR before any run. This page says what each one showed, how to run
it again, and what is not proved yet.

Sections 1 to 7 ran on a laptop, before the first deploy. Section 8 is the deployed agent on
dev. Section 9 is prod. Section 10 is the speed release (prod since 17 Dec 2026). Section 11 is the
two endings, local; section 12 is the two endings on dev and prod. The last section lists what
is still not proved.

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

`tests/demand_agent/test_demand_sdk_client.py`. The SDK's `ClientFactory` reads the public card, picks a
binding from it, and opens, reads and signs one review. It gets nothing from us but the two
tokens and the typed parts. It passes in both bindings the card offers: JSON-RPC and HTTP+JSON.

## 3. The two sides joined

`tests/demand_agent/test_demand_interop.py`. One process, nothing faked between the agents:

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

`python -m eval.demand_agent_eval`. 232 cases on 16 Dec 2026, 235 since 17 Dec (section 11), each through the real app over HTTP. The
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
- The same set runs offline in CI on both Python versions (`--fake`: an offline note writer and one backtest reused), also 232 of 232 (235 of 235 since 17 Dec).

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
| A sign-off was two writes; a function frozen between them left a review signed but not finished | One conditional write in the request handler; the executor never runs for a sign-off | `tests/demand_agent/test_demand_executor.py`, `tests/demand_agent/test_demand_store.py` (the refused second write on both tables; eight signers at once, one winner, on SQLite and on a real DynamoDB table) |
| A worker stopped by its time limit left the review "working" and blocked the month | A review with no write for 15 minutes fails on the next read | `tests/demand_agent/test_demand_store.py`, `tests/demand_agent/test_demand_interop.py` |
| A daily cap of 0 let one review in on DynamoDB | Refused before the write | `tests/demand_agent/test_demand_store.py` |
| Two reviews opened in the same instant could collide on the day counter | A transaction conflict is tried again | `tests/demand_agent/test_demand_store.py` |
| The two sides named the trace id differently in their logs | Both write `trace_id` and `task_id` | `tests/demand_agent/test_demand_interop.py` |
| Typed parts had snake_case keys | camelCase on the wire | `tests/demand_agent/test_demand_review_contract.py`, conformance run B |
| A percent-encoded path was not decoded in the Lambda entry | Decoded as a web server does; an encoded slash matches no route | `tests/demand_agent/test_demand_lambda.py` |
| A non-text task id or method made the door fail with a 500 | A plain 400 | `tests/demand_agent/test_demand_door.py` |

## 8. On dev (16 Dec 2026, `release-d2aaa1c`)

The agent is deployed on dev: two Lambda functions on the pipeline image, their own roles, the
task table, a Cognito resource server with three scopes, a machine client and the group
`demand-planner`. The deploy role created all of it in one apply, with no refused call.

### What the deploy found first

The first deploy (`c9ba0aa`) failed its smoke test: the agent's address answered 502.

- **Cause.** The image's source files were packed `rw-------`. Python packs a file that way when a zip is made on Linux. CodeBuild and Docker keep the mode, so the files belonged to root alone. Lambda runs a function as another user, and the import failed with "Permission denied".
- **It was older than this release.** The image of `release-941b1d0`, the one on prod, has the same modes (read layer by layer from the registry). Nothing had shown it: the image's own command is the forecasting pipeline, only the monthly schedule calls it, and the function last ran on 5 December.
- **What it would have cost.** Prod's schedule is on. Its run on 1 January would have failed the same way.
- **Fix (`d2aaa1c`).** Every file is packed `rw-r--r--`, and a test checks it. Every deploy now sends the pipeline function `{"check": "imports"}`: it loads the whole pipeline and every model library, and runs nothing. That step passed on dev.

No test before the deploy runs the image. The pull request, the local run on real models and
2,471 tests were all green.

### The deployed agent, checked

| Check | Result |
|---|---|
| The public card, at the function's address | 200. One skill, `review-forecast`. Two bindings, JSON-RPC and HTTP+JSON, both 1.0. No streaming, no push |
| A task call with no token, or a made-up token | 401 |
| Machine sign-in on the real pool (client credentials, Cognito Lite tier) | A token for each of the three scopes |
| The door, on Lambda, with those real tokens | Verified against Cognito's keys. Read scope: a missing task is 404, the list is 200 (real table, the function's own role). Request scope on a read: 403 `missing_scope`. Read scope on a send: 403 `missing_scope` |
| A send with the right scope and no person's token | 403 `no_user`. The same with a made-up person's token |
| JSON-RPC `GetTask` with a real token | Answers "Task not found" |
| The sales assistant on dev | `/api/health` reports the agent on and its card read. The public review route answers. A signed-out request to open a review gets 401 |
| The page on dev | The June 2013 investigation shows the panel under the Forecast check; a signed-out visitor sees "Sign in to ask for a review". Eleven of eleven older example questions answer as before. No console error |
| The smoke test of the deploy | Passed: the card, the 401, the review route, and an investigation with no failed agent |

### One review through the deployed worker

Two reviews ran on the deployed worker function, on the deployed image: real S3, real
DynamoDB, real Bedrock.

| | Components, June 2013 | Bikes in Canada, June 2013 |
|---|---|---|
| Worker | cold start | warm |
| Answer to "open a review" | 1.2 s | 0.9 s |
| Verdict ready after | 137 s | 60 s |
| Verdict | raise at the next model review | raise at the next model review |
| Note | by the model, passed the code check | by the model, passed the code check |
| Note cost | $0.0001 | $0.0001 |
| The asker signs | refused, `not_a_planner` | refused, `not_a_planner` |
| A planner signs | completed | completed |

- **How it was driven.** No person had signed in on dev, and a real person's token needs one. So the front door's code ran on a laptop with dev's own settings: real machine tokens, the real task table, and the real hand-off to the worker function. Only the person's token came from a local test key. The worker did the review in the cloud. The test's rows were deleted afterwards.
- **A review is slower on Lambda than on a laptop**: 60 seconds warm and 137 seconds from a cold start, against 24. The eight models are re-tested on all 40 bottom series, in one process, on a slower processor. A cold start adds the model libraries' load time. The page shows each step while it waits. Section 10 changed these numbers.
- **A cold start runs past Lambda's 10-second limit for loading code.** Lambda then loads it again inside the call. It costs seconds, not correctness.

### Eight signers on the real table

`DEMAND_TEST_TABLE=aref-dev-demand-tasks pytest tests/demand_agent/test_demand_store.py -k eight_signers`:
eight threads sign one review at the same instant on the real DynamoDB table. One winner, in
four runs of four. The test deletes its rows.

### A signed-in person asks, a second person signs (the dev page)

One review, start to end, on the deployed page, service, front door and worker. Series `total`,
June 2013. Task `60c199a6`, trace `e30e4233ec5247fa988bc0de882d94d9`.

| Time (UTC, 16 Dec) | Log group | Line |
|---|---|---|
| 07:24:29 | `aref-dev-service` | `demand_review_opened`, state submitted |
| 07:24:29 | `aref-dev-demand` | `demand_opened`, then `demand_dispatched` |
| 07:24:32 | `aref-dev-demand-worker` | `demand_worker_started` |
| 07:24:34 | `aref-dev-service` | `demand_review_state`, working |
| 07:25:50 | `aref-dev-demand-worker` | `demand_worker_ready`: verdict watch, note by the model, 1 model call, $0.000098, 77.9 s |
| 07:25:51 | `aref-dev-service` | `demand_review_state`, input_required |
| 08:26:59 | `aref-dev-demand` | `demand_signed`, approve |
| 08:27:00 | `aref-dev-service` | `demand_review_decided`, completed, approve |

- **The asker was a person signed in with Google.** The front door wrote the review under its own role and started the worker three seconds later. Those were the two rights of that role not yet used for real.
- **The verdict equals the laptop run.** Watch: forecast 11,505, actual 9,662, 19.1% over, 3.7 times the typical miss of 5.2%. From the ask to the verdict: 81 seconds.
- **A user outside the group saw no buttons.** The page said "Only a demand planner can sign this review."
- **A second person signed.** A test user in `demand-planner` approved on the page, with a comment. The page shows four steps done and "Approved by a demand planner on 16 Dec 2026 (you)". The stored task is `TASK_STATE_COMPLETED`, version 12, and the signer's id differs from the asker's.
- **One query by trace id** returns 4 lines from the service, 3 from the front door and 2 from the worker. The stream function has none: a review does not use the stream.
- **No error line** in the four log groups after the fixed image went live (06:45 UTC onwards). The page's console had none.

What this run found: the asker was the only demand planner on dev. The agent refuses a sign-off
from the asker, and a waiting review does not expire. So nobody could sign it. A second planner
was added for the check and removed afterwards. It is a limit in the ADR, and the
[runbook](../runbooks/demand_agent.md) says how to unblock it.

## 9. On prod (16 Dec 2026, `release-d2aaa1c`)

Promoted with "Promote to prod" (run 10) after the dev check above. Every step succeeded:
the plan (any delete or replace is refused), the apply, "Check that the pipeline image loads",
the knowledge-graph load and the smoke test with the demand checks.

| Check | Result |
|---|---|
| Agent card on prod's own address | 200: skill `review-forecast`, JSON-RPC 1.0 and HTTP+JSON 1.0, schemes `agentToken` and `userToken` |
| Task call with no token; with a made-up token | 401; 401 |
| `/api/health` | `demand.enabled` true |
| Signed-out `POST /api/me/reviews` | 401 |
| Three example investigations through prod's stream | all answered, every task done, June carries the review target |
| Eleven older example questions on the page | all as before; no console error |

One review on the live page, series `total`, June 2013. Task `dfb0ff5b`, trace
`2bde9f9584a04abaa19cd814c3107a76`.

| Time (UTC, 16 Dec) | Log group | Line |
|---|---|---|
| 08:41:29 | `aref-prod-service` | `demand_review_opened`, state submitted |
| 08:41:29 | `aref-prod-demand` | `demand_opened`, then `demand_dispatched` |
| 08:41:32 | `aref-prod-demand-worker` | `demand_worker_started` |
| 08:41:34 | `aref-prod-service` | `demand_review_state`, working |
| 08:42:12 | `aref-prod-demand-worker` | `demand_worker_ready`: verdict watch, note by the model, 1 model call, $0.000098 |
| 08:42:14 | `aref-prod-service` | `demand_review_state`, input_required |
| 08:44:06 | `aref-prod-demand` | `demand_signed`, approve |
| 08:44:06 | `aref-prod-service` | `demand_review_decided`, completed, approve |

- **A test user asked; a second person signed.** The asker saw the verdict and no buttons. The planner, signed in with Google, saw Approve and Decline, and approved with a comment. The stored task is `TASK_STATE_COMPLETED`, and the signer's id differs from the asker's.
- **43 seconds from the ask to the verdict.** The worker's own report line says 41.1 seconds, after a 1.9-second start from cold.
- **The figures equal dev's and the laptop's**: forecast 11,505, actual 9,662, 19.1% over, 3.7 times the typical miss of 5.2%.
- **No error line** in prod's service, stream, front-door, worker or pipeline log groups in the hour around the promote.

## 10. Review speed (16 Dec 2026, `release-873ad38`, on dev)

The review was slow: 60 seconds warm and 137 from a cold start on dev (section 8). This release
makes it faster and changes nothing the agent claims.

### Measured before any change (a laptop, one processor)

| What | Seconds |
|---|---|
| The whole re-test, eight models | 24.8 |
| `auto_arima` alone | 19.7 |
| `auto_ets` alone | 3.8 |
| The other six together | 1.3 |
| The same re-test on 2, 3, 4, 6 and 9 threads | 29.9, 31.1, 31.0, 31.5, 28.9 |

- **Threads gave nothing.** The ARIMA fit holds Python's lock, so threads wait for each other.
- **Loading code later would gain nothing.** The worker's start-up took 2 seconds.

### What changed

- **One process per CPU for the two slow families.** `auto_ets` and `auto_arima` fit one model per series. The worker deals the 40 bottom series into one group per CPU, longest series first, and re-tests each group in its own process (`demand_agent/retest.py`).
- **Two CPUs.** The worker's memory went from 2,048 to 3,008 MB. Lambda gives CPU with memory, and two CPUs at this size.
- **`lgbm_global` is never split.** It is one model trained on all series, so a split would change its numbers. A test proves that it would.
- **A fallback.** If a child process fails or runs past 60 seconds, the parent kills what is left and re-tests that model in one process. After one failure the worker stops splitting.

### Same numbers, proved three ways

| Where | What ran | Result |
|---|---|---|
| Tests (`tests/demand_agent/test_demand_retest.py`) | The split frame against `run_backtest`'s, real models: `auto_ets` in 2 and 6 groups, `auto_arima` in 2, and one series per group | Equal, value for value |
| CI on Linux, Python 3.12 and 3.13 | The same with real processes (3 workers), a failing child and a hanging child | Equal; the fallback ran; no child left |
| The dev worker itself | `{"check": "retest", "compare": true}`, five calls: both families split and in one process | Equal every time, 8,640 rows, data hash matches |

### Measured on the dev worker (3,008 MB, 2 CPUs, 2 processes)

| | Before (`release-d2aaa1c`) | Now (`release-873ad38`) |
|---|---|---|
| Verdict ready, warm worker | 60 s | 26 s and 25 s (two reviews) |
| Verdict ready, cold start | 137 s | 45 s (one review) |
| The worker's own time, warm | 58.3 s | 23.9 s and 23.4 s |
| The worker's own time, cold | 77.9 s and 98.6 s | 39.4 s |

| On the same warm worker (four calls) | In one process | Split in two |
|---|---|---|
| `auto_arima` | 24.9 to 25.4 s | 17.9 to 18.6 s |
| `auto_ets` | 2.8 to 2.9 s | 2.1 to 2.2 s |
| The whole re-test | about 30 s | 21.9 to 22.7 s |

- **The reviews were real.** Components and Bikes in Canada, June 2013, driven as in section 8: real machine tokens, the real table, the deployed worker. Same verdicts and figures as before. The test's rows were deleted.
- **What part is the split.** About 8 of the seconds saved, measured on one worker. The rest came with the larger worker.
- **Lambda's speed varies between runs.** Prod's one review on the old settings took 43 seconds, faster than any old run on dev. So read the before-and-after as dev's, not as a law.
- **Two processes did not halve the time.** `auto_arima` took 18 seconds against 25, not 12.5. The two groups are balanced: on a laptop they cost 10.5 and 10.7 seconds. Why Lambda's two CPUs gave less was not measured.
- **The fallback did not run.** No `demand_worker_retest_in_one_process` line and no error line in the worker's log.
- **The cold start was forced.** A timing call kept the warm worker busy, so the review landed on a new one (start-up 3.7 seconds).

## 11. Two endings and "Run again" (17 Dec 2026, local, real note model)

What changed is in ADR-0036, section "What changed on 17 Dec 2026". This section is what was measured before the push.

- **The contract set on the real note model: 235 right, 0 wrong outcome, 0 wrong number, 0 leaked** (`eval/results/demand_agent_eval_2026-12-17.json`, commit `5cc990b`, the same copy of the production store as section 4).

| Kind | Cases | Right |
|---|---|---|
| Every series-month in the store | 180 | 180 |
| Door rules | 34 | 34 |
| Malformed requests | 8 | 8 |
| Sign-off rules | 7 | 7 |
| A second request while the first runs | 2 | 2 |
| Run again (after a completed review, over a waiting one, on a full day) | 3 | 3 |
| Daily cap | 1 | 1 |
| **All** | **235** | **235** |

- **The endings.** Of the 14 accepted reviews, 6 waited for a planner (all "raise at the next model review") and 8 were completed by the agent (7 watch, 1 keep). The verdicts are the same 14 as on 16 Dec.
- **Run again.** After a completed review a new one opened; over a waiting review the new one replaced it in one write and the old one ended `CANCELED`; on a full day nothing was written and the waiting review stayed as it was. The two new reviews' notes cost $0.0002.
- **Speed and cost.** Median 24.6 s per accepted review on a laptop (95th percentile 26.2 s), 14 model calls, $0.0014 in all.
- **Race on the real table.** Two takeovers of one waiting review at the same instant, on `aref-dev-demand-tasks`: exactly one winner (`tests/demand_agent/test_demand_store.py`, `DEMAND_TEST_TABLE`). The test's items were deleted.
- **Both agents locally, the real page, the real note model.** June 2013 total: watch, completed by the agent in 38 s; "Run again" opened a new one (32 s) and the old one stayed completed. Components, June 2013: raise at the next model review, waiting in 34 s; "Run again" replaced it (27 s), the old one ended canceled with the replacement text. The asker saw "Only a demand planner can sign this review"; the planner saw Approve and Decline, signed, and the page showed the signature. No console error, no error line in either agent's log. The eight standing guardrail probes gave the answers they must.
- **What the tests found.** A "Run again" that the agent refused (a full day) pointed our record of the month at the refusal, so the page lost the review that still waited, and a later plain ask would have replaced it. Fixed in `core/demand_review/links.py` (`keep_pointer`) before the push; `tests/demand_agent/test_demand_review_routes.py` keeps it fixed.

## 12. Two endings on dev and prod (17 Dec 2026)

- **Dev** ran the release from `923f5c2` (deploy 38) and passed the same clicks before the promote.
- **Prod** got it with `release-13ecfc0` ("Promote to prod" run 11), together with the speed release. On the live page, signed in as the planner:
  - June 2013, "Run again": a watch verdict, completed by the agent itself in 29 seconds, no sign-off.
  - "Why did Components units fall in June 2013?": a re-evaluate verdict, waiting for a planner after 24 seconds.
  - "Run again" on that waiting review replaced it in one write: the old review CANCELED, the page said "Replaced by ...".
  - No error line in `aref-prod-demand`, `aref-prod-demand-worker` or `aref-prod-service`; no console errors.

## Not proved yet

- **The refusal of a planner who asked (`four_eyes`) on the deployed door.** The asker did not try to sign. Tests and the contract set cover it; the deployed door has refused only a signer outside the group.
- **The speed release's numbers on prod.** It is on prod since 17 Dec 2026 (`release-13ecfc0`); section 10's timings are dev's, and prod's reviews were timed only in section 12.
- **A worker with more than two CPUs.** Lambda gives two at 3,008 MB and more above it. Whether this account allows a larger setting was not tried.
- **A second product calling the agent.** The sales assistant is the only caller we operate. The SDK client and the kit stand in for "another team's agent".

## Run it again

```bash
pip install -e ".[dev,forecast,mcp,api,a2a]" && python samples/load_adventureworks.py
pytest -q tests/demand_agent/test_demand_*.py                      # every demand test, offline
python -m eval.demand_agent_eval --fake                # the contract set, offline, $0
python -m demand_agent.conformance --port 8765         # then the kit: pytest tests/compatibility/ --sut-host=http://127.0.0.1:8765
python -m demand_agent --db samples/adventureworks.sqlite --store forecasting/out/forecast_store.sqlite --dev-key-out key.json
```

A real-model run needs AWS credentials with Bedrock access in ap-south-1:

```bash
python -m eval.demand_agent_eval --provider bedrock-converse --model google.gemma-3-12b-it \
  --store <forecast_store.sqlite> --db samples/adventureworks.sqlite --max-usd 0.05
```
