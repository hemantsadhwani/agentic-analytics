# 36. Forecasting gets its own agent, and the sales assistant reaches it over A2A

**Status:** decided and built 16 Dec 2026. Measured locally on real models and on a copy of the production forecast store, then deployed to dev the same day (`release-d2aaa1c`; section "What it showed"). **Live on prod since 16 Dec 2026** (`release-d2aaa1c`, promoted after the dev check; item 9 below).

**Amended 17 Dec 2026** (section "What changed on 17 Dec 2026"): the agent completes a review itself when its verdict asks for nothing, a planner signs only a verdict that asks for a model review, and a month can be reviewed again.

**Amended 29 Dec 2026** (last section): the control tower may ask for a review without a person. On dev and live on prod since 29 Dec 2026. It was seen working on both ([dev](../runbooks/first_deploy_of_the_tower.md#record), [prod](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).

**In one line:** The sales assistant can now ask a second, separately deployed agent to review a forecast. The two exchange typed parts over the A2A protocol, each trusts only its own data, and the second agent's own person signs a result that asks people to act.

## The problem
The four specialists of ADR-0035 share one owner, one deployment and one trust boundary. That is the right shape for them, and it means the product shows no agent-to-agent boundary at all.
A real company has that boundary. Sales owns the sales assistant. Supply chain owns the forecasts. When an investigation finds that a month fell outside the forecast band, the sales side should not judge the forecast model. It should ask the team that owns it.
Forecasting here is already a separate deployment with its own role, image, data and schedule (ADR-0023). What it lacks is a front door another agent can find, sign in to, and hand a task.

## What we chose

```mermaid
flowchart LR
    U[Person on the Investigate page] --> S[Sales assistant]
    S -->|1 fetch the card| C[Agent card: public]
    S -->|2 two tokens| T[Cognito: client credentials + the person's own token]
    S -->|3 SendMessage: series + month| F[Demand agent: front door]
    F -->|store, then hand off| Q[(Task table)]
    F -->|async| W[Worker: re-test 8 models, verdict by code]
    W --> Q
    S -->|4 GetTask| F
    W -->|keep, watch: COMPLETED by the agent| Q
    P[Demand planner: a second person] -->|5 decision, only on a verdict that asks for a model review| F
    F -->|COMPLETED, signed| Q
```

- **A second agent with one skill.** `review-forecast`: "review the forecast of this series for this month". It lives in its own package (`demand_agent/`), with its own two functions, role, task table, log groups and web address.
- **A2A 1.0, with the official SDK on the agent's side.** The agent publishes a card at `/.well-known/agent-card.json`. The card names the skill, both bindings it serves (JSON-RPC and HTTP+JSON) and how to sign in.
- **The caller uses plain HTTP.** The sales assistant speaks the HTTP+JSON binding with no SDK. The protocol is the contract; a caller needs nothing from us.
- **Typed parts only.** The request is a series and a month: no figure, no free text. The answer is a typed verdict. Neither agent puts the other's text into a model prompt. The agent's short note is shown to the person, labelled as the agent's words.
- **Each side trusts its own data.** The demand agent ignores what the caller believes. It reads its own forecast store. If its own record says the month was inside the band, it refuses.
- **It proves it can reproduce its forecast before it judges it.** The sales history must hash to the value stored with the forecast run. The champion model's re-run must match the stored forecast. A failed check ends the task as failed.
- **Code decides the verdict.** The worker re-tests all eight models on every backtest origin. Three outcomes, by fixed rules: keep the champion, watch the series, or raise it at the next model review. The margin is the promotion gate's own (ADR-0011). A model writes only a note of at most three sentences, and code checks it.
- **Store, then hand off.** A Lambda freezes after it answers, so nothing may run "in the background". The front door stores the task, starts the worker, and only then answers. The worker writes each state to the table. The caller reads the task again to see it move.
- **A person signs what asks people to act, and nothing else.** A fixed rule in the agent picks the ending. "Raise this series at the next model review" asks the planning team to do something, so the task waits at `INPUT_REQUIRED` for a demand planner. "Keep" and "watch" ask for nothing, so the agent completes those itself, with no sign-off. The caller cannot choose the ending.
- **The agent's own person signs.** The planner cannot be the person who asked. The demand agent enforces both rules itself, from tokens it verified itself.
- **A sign-off is one write.** Signed and completed together, or nothing. The write goes through only if nobody changed the review since it was read. Two planners who sign in the same instant get one winner; the other is told the review is finished.
- **Two writers, no lost update.** The front door and the worker write the same task from two functions. States only move forward. A write that lost a race is refused, and the SDK is told with its own signal, so it reloads the task instead of writing an older copy.
- **No review stays "working" for ever.** The worker has a hard time limit. If it is stopped, no code runs to say so. So every read checks: a review with no write for 15 minutes is failed there and then, and its month can be asked again. Nothing is scheduled; nothing runs when idle.
- **Two tokens on every call that acts for a person.** One says which agent is calling and what it may do (OAuth2 client credentials, one narrow scope per call). One says for whom (the signed-in person's own access token). The demand agent checks both against the identity provider's keys.
- **Idempotent and bounded.** A repeated message, or a second request while a review of that series and month is running, is refused with a pointer to the review that exists. A daily cap bounds the cost.
- **A month can be reviewed again.** A finished review does not block a new one. A review that still waits for a planner is replaced by a newer one: the old one is canceled and the new one stored in one write, or nothing changes. The planner never has two reviews of one month to sign.
- **A kill switch.** `DEMAND_ENABLED` off: the page shows no panel and the sales assistant calls nothing. The switch changes an environment value only.
- **The agent never changes a production forecast.** It gives a signed opinion. The monthly pipeline and its gate still decide what is promoted.

### The task, state by state

| What happens | A2A state |
|---|---|
| The request passed the door and was stored | `TASK_STATE_SUBMITTED` |
| The re-test runs ("model 3 of 8") | `TASK_STATE_WORKING` |
| The verdict asks for a model review and waits for a demand planner | `TASK_STATE_INPUT_REQUIRED` |
| The verdict asks for nothing: the agent completed the review itself, with no sign-off | `TASK_STATE_COMPLETED` |
| A planner approved or declined a waiting review | `TASK_STATE_COMPLETED`, with the sign-off |
| The agent refused: unknown series, too little history, no record, inside the band, duplicate, daily cap | `TASK_STATE_REJECTED` |
| An integrity check failed, the worker failed twice, or it stopped without a word | `TASK_STATE_FAILED` |
| The caller canceled before a verdict, or a newer review replaced one that waited | `TASK_STATE_CANCELED` |

### MCP here, A2A there
The forecast check inside an investigation still reads the store through MCP tools. There the caller runs a tool and stays in charge: it gets rows back at once.
The review goes over A2A. There a peer owns the task. It may refuse. It takes half a minute. It may wait for its own person. Those four things are what a task protocol is for, and a tool call has none of them.

## What the spike showed (16 Dec 2026, before any design was fixed)
Run with `a2a-sdk` 1.4.1 on a throwaway server; none of it is in this repo.

- **The SDK fits store-and-dispatch.** An executor that stores the task as submitted and returns makes `SendMessage` answer at once. `GetTask` reads the store on every call. A later message with the same task id reaches the executor with the stored task.
- **The hand-off must come before the first event.** With `returnImmediately`, anything the executor does after its first event is lost when the event loop closes. So: store, hand off, then answer.
- **The SDK ships no DynamoDB task store.** We write one: about one class, with conditional writes so the worker and the front door cannot overwrite each other.
- **The SDK enforces no sign-in and no idempotency.** Both are ours. Sign-in is checked at the door, before the SDK sees the request, so a refusal is a real 401 or 403.
- **The work is real.** Re-testing the eight models takes about 25 seconds on a laptop. That is why the task is asynchronous, and why it has a state to show.
- **The conformance kit expects answers inside one call.** It drives a server by message-id prefixes and wants the final state in the reply. An asynchronous skill cannot give that. So we run the kit twice and publish both results: once against our server stack with the kit's own test behaviours, once against the real skill.
- **Fifteen of 180 series-months on the production store fall outside the band.** One of them belongs to a series too short for any model, which the agent refuses. The fixed rules give the other fourteen 7 watch, 6 raise at the next review, 1 keep. The thresholds were written before that table was made and were not changed after. (The spike's first table counted all fifteen and showed 8 watch; the build applies "too short" first, as the design says.)

## What the code review changed (16 Dec 2026, before anything was deployed)
The first build passed its own checks. Reading it against the SDK's source found four holes. Each was fixed and has a test.

- **The sign-off was two writes** (fill the verdict, then complete), sent as two SDK events. A function frozen between them would leave a review signed but not finished, open to a second signature. Now the request handler does one conditional write and the executor never runs for a sign-off.
- **A worker stopped by its time limit left the review "working".** It also blocked a new request for that month. Now a stalled review fails on the next read.
- **A daily cap of 0 let one review in on DynamoDB.** The condition treated "no counter yet" as room. Now a cap of 0 is refused before the write.
- **Two reviews opened in the same instant could collide on the day counter.** DynamoDB reports that as a conflict, not as a failed condition. Now the write is tried again a few times.

One more seam was found by joining the two sides in one test (`tests/demand_agent/test_demand_interop.py`): the two agents named the trace id differently in their logs. Both now write `trace_id` and `task_id`.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A plain REST endpoint for "review this forecast" | It works for one caller. A2A gives a standard card, task states, refusal and multi-turn, so another team's agent can use ours with no code from us. We prove that with a client and a test kit we did not write. |
| An MCP tool that returns the review | A tool call returns once. This task refuses, runs for half a minute, and waits for a person. That is a task, not a tool. |
| A2A between the four specialists as well | One owner, one deployment, one trust boundary. A protocol there adds cost and no value (ADR-0035). |
| The agent re-forecasts, or changes the forecast | The pipeline and its gate own that (ADR-0011). An agent that could overwrite a forecast on request would bypass the gate. It gives a signed opinion only. |
| A what-if skill ("what if we add a promotion?") | Promotions and price are not in the forecasting model (ADR-0010). The agent would be inventing. |
| A model decides the verdict | The verdict is arithmetic against fixed thresholds. Code is right every time and costs nothing. The model writes the note only. |
| The caller sends the figures it saw | Then the agent would be judging the caller's numbers. It reads its own record, and refuses when the record disagrees with the request. |
| Wait for the result inside one request | The work takes longer than a web request should. A frozen Lambda also kills in-process work. Store-and-dispatch survives both. |
| Step Functions for the review | One worker, one retry, about half a minute. A queue of states would add a service and show nothing new. |
| Push notifications from the agent | The caller would have to trust a pushed body. It pins one card address and reads the task itself. Polling a table-backed task is cheap. |
| One token: only the caller's own (client credentials) | The agent would learn who the person is from an unsigned field. Four-eyes would rest on the caller's word. |
| One token: only the person's | Then the agent could not tell the sales assistant from anything else that holds a user token. |
| Token exchange (RFC 8693), one token naming both | The right answer where the identity provider offers it. Cognito does not: its token endpoint has three grants and no exchange. Two verified tokens carry the same two facts. |
| A signing key in KMS for the caller | A strong design. It needs KMS rights that the deploy role and the permissions boundary do not have (ADR-0026). We did not widen them for this. |
| SigV4 (IAM) on the function URL, as the MCP function uses | AWS checks the caller before the function runs, and it is free. But a card cannot be public behind it, and no outside A2A client can sign it. That defeats the reason for A2A. |
| The sign-off as SDK events from the executor | Two events are two writes, and any error raised there makes the SDK mark the task failed. A bad request would destroy a review. One conditional write in the handler has neither problem. |
| A scheduler that sweeps stalled reviews | It would run every few minutes for something that almost never happens, and cost money while idle. Checking on read costs nothing and is exact at the moment someone looks. |
| The SDK's versioned task store and event stream (its cluster mode) | Built for several copies of one server sharing live streams. We have no streams. Our store raises the same "written by someone else" signal the SDK already understands, which is all we need from it. |
| The official SDK on the caller's side too | It would add protobuf and Google's API core to the sales assistant for four HTTP calls. The agent's side proves the SDK; the caller's side proves the wire. |

## What it costs us
- **A second deployable to run.** Two more functions, one table, one more client in the user pool, one more group. All of it costs nothing while idle: the functions and the table bill per use, and the machine client bills per token it issues.
- **Two tokens are more moving parts than one.** A real token exchange would be simpler to explain. We name the limit instead of hiding it.
- **The person's token travels one hop further.** The demand agent could replay it against the sales assistant until it expires (one hour). With token exchange it would carry the demand agent as its only audience. We do not store or log it on either side.
- **The client secret sits in the functions' encrypted environment and the encrypted Terraform state.** Secrets Manager is the better home. Neither the deploy role nor the boundary grants it today.
- **The demand agent trusts the sales assistant's user pool.** One identity provider serves both sides here. Two companies would federate.
- **The verdict is narrow.** It says whether another model did better on this series, and how unusual the miss was. It does not say why demand moved. Nothing in the forecasting data could.
- **Thirty seconds, most of it one model family.** The re-test repeats work the monthly run already did, because the store keeps scores per level, not per series. Storing per-series scores would make the review instant. We kept the store's contract unchanged for this release. Since `release-873ad38` the two slow families are re-tested in one process per CPU, with the same numbers (step 10).
- **Some reviews wait for a human.** A review that asks for a model review and that nobody signs stays at `INPUT_REQUIRED` until its record expires or a newer review replaces it. That is the design: the agent's team decides when.

## What it showed
Items 1 to 7 were measured on 16 Dec 2026 before the first deploy; item 8 is dev; item 9 is prod. Details, commands and files: [the evidence page](../evidence/a2a_demand_agent.md).

1. **Conformance.** The official A2A test kit (`a2aproject/a2a-tck` at `5e6f37c`, spec 1.0.1), two runs.
   - Our server stack with the kit's own test behaviours: **133 passed, 0 failed**, 130 skipped. By requirement: MUST 60 passed, 0 failed; SHOULD 9 passed, 0 failed; MAY 3 passed. The skips are gRPC, streaming and push notifications, which the card says the agent does not offer.
   - The real skill behind a fixed identity: **99 passed, 10 failed**, 154 skipped. All ten failures are one thing: the kit asks for a text, file or data artifact, or a direct message, by its own message ids. A forecast-review skill refuses those requests, by design.
   - The kit found one true fault on the way: our typed parts used snake_case keys. The wire is camelCase now.
2. **A client we did not write.** The official SDK's own client reads the card, picks a binding and opens, reads and signs a review, in both bindings (`tests/demand_agent/test_demand_sdk_client.py`).
3. **The two sides joined.** The sales assistant's routes and its plain-HTTP client against the agent's real Lambda entry, the SDK, the store and the real worker, in one process (`tests/demand_agent/test_demand_interop.py`): one review from the question to the signature, the late refusals, the duplicate pointer, a stalled review.
4. **The contract set** (`eval/demand_agent_eval.py`), 232 cases through the real app, on a copy of the production store with the real note model: **232 right, 0 wrong outcome, 0 wrong number, 0 leaked.** 180 are every series-month in the store (14 accepted, 166 refused by the agent's own data), 34 are door rules, 7 sign-off rules, 8 malformed requests, 2 duplicates, 1 cap.
5. **Real runs.** 14 accepted reviews: 7 watch, 6 raise at the next review, 1 keep. Every note was the model's and passed the code check on the first try. One review takes about 24 seconds on a laptop (median 23.9 s, 95th percentile 24.8 s) and costs about $0.0001 for the note. The front door answers in about 20 ms.
6. **The note model was picked by a run.** Gemma 3 12B and DeepSeek V3.2 each wrote all 14 notes. With the first prompt Gemma's were true but hard to read, and DeepSeek wrote "within the band" about a miss outside it. We fixed the prompt and added a code rule. Then both wrote 14 of 14 on the first try, equally clear. Gemma costs about nine times less, so it is the default.
7. **One trace id on both sides.** In the joined test one id selects the sales assistant's lines, the front door's and the worker's, and no token is in any line or in the stored task. The same query on the deployed log groups is in the runbook. On dev the worker's lines carry the id; the query across all four groups waits for the first review asked by a signed-in person (item 8).
8. **On dev** (`release-d2aaa1c`, 16 Dec 2026).
   - The card is live. A call with no token gets 401. Machine sign-in works on the real Cognito pool for all three scopes. The deployed door verifies those tokens, reads the real table under its own role, and answers 403 `missing_scope` and 403 `no_user` where it must, in both bindings.
   - Two reviews ran through the deployed worker: real S3, DynamoDB and Bedrock. Both ended in a verdict, a model-written note that passed the check, a refused signature from the asker and an accepted one from a planner.
   - Eight signers at the same instant on the real DynamoDB table: one winner, four runs of four.
   - **A review takes 60 seconds on a warm worker and 137 seconds from a cold start**, against 24 on a laptop. (Step 10 changed this.)
   - The first deploy failed its smoke test, and the cause was older than this release: the pipeline image's files were readable by root alone, so no function on it could load its code. The forecasting function had not run since 5 December, and prod's run on 1 January would have failed. Fixed, tested, and every deploy now makes that function load its code.
   - One review ran start to end on the dev page: a person signed in with Google asked, the deployed door wrote it and started the worker, the verdict came 81 seconds later, and a second person in `demand-planner` approved it. One trace id selects its lines in the service's, the door's and the worker's log groups.
9. **On prod** (`release-d2aaa1c`, promoted 16 Dec 2026).
   - The promote applied with no refused call, the pipeline image loaded its code, and the smoke test passed with the demand checks.
   - The card is live; a call with no token and one with a made-up token both get 401.
   - One review ran on the live page: a test user asked for June 2013, the verdict (watch) came 43 seconds later, and a second person in `demand-planner` approved it. One trace id selects its lines in the service's, the door's and the worker's log groups. No error line in any of them.
   - The three example investigations and the eleven older example questions gave the same answers as before.
10. **Review speed** (`release-873ad38`, on dev 16 Dec 2026; on prod since 17 Dec 2026, `release-13ecfc0`).
   - **What we measured first.** On one processor the re-test takes 24 seconds, and `auto_arima` is 20 of them. Threads gave nothing: 29 to 31 seconds on 2 to 9 threads, because the ARIMA fit holds Python's lock. The worker's start-up was 2 seconds, so loading code later would gain nothing.
   - **What changed.** `auto_ets` and `auto_arima` fit one model per series, so no series' forecast depends on another's. The worker deals the 40 bottom series into one group per CPU and re-tests each group in its own process (`demand_agent/retest.py`). The worker's memory went from 2,048 to 3,008 MB, which is where Lambda gives two CPUs. `lgbm_global` is one model for all series, so it is never split.
   - **The claim did not change.** It is the same backtest on the same series and cutoffs. A test proves the split frame equals the plain one, value for value, with the real models. The worker can prove it on itself: `{"check": "retest", "compare": true}` ran five times on dev and reported equal frames each time (8,640 rows).
   - **Measured on dev.** Two reviews on a warm worker reached the verdict in 26 and 25 seconds, and one from a cold start in 45. Before, dev took 60 and 137. The verdicts and figures are the same as before.
   - **What part is the split.** On the same warm worker the whole re-test took 22 seconds split and 30 in one process (`auto_arima` 18 against 25). The rest of the gain came with the larger worker. Lambda's speed also varies from run to run: prod's one review on the old settings took 43 seconds.
   - **If a process fails or hangs.** The parent waits 60 seconds, kills what is left, and re-tests that model in one process. After one failure the worker stops splitting. A log line says so (`demand_worker_retest_in_one_process`); it has not appeared.
11. **Two endings, measured locally** (17 Dec 2026, before the push). The contract set, now 235 cases with three "Run again" cases, on the same store copy and the real note model: **235 right, 0 wrong outcome, 0 wrong number, 0 leaked**. 6 reviews waited for a planner, 8 were completed by the agent; the 14 verdicts did not change. Two takeovers of one waiting review at the same instant on the real dev table: one winner. Evidence page, section 11.
12. **Two endings, live** (dev since 17 Dec 2026, `923f5c2`; **prod since 17 Dec 2026**, `release-13ecfc0`). On prod, signed in: June 2013 "Run again" was completed by the agent in 29 seconds; "Why did Components units fall in June 2013?" waited for a planner (24 seconds); "Run again" on it replaced the waiting review (the old one canceled, "Replaced by ..."). No error line in the service's, door's or worker's log group. Evidence page, section 12.

## What changed on 17 Dec 2026

**The problem.** Every review waited for a second person. To show one review end to end, somebody had to ask with one account and sign with another. That is two sign-ins to show one protocol, and the signature hid what the page was there to show: a peer agent that takes a task, works and answers. A finished review also held its series and month for 90 days, so each month could be shown live once.

**What we chose.**

- **The ending follows the verdict** (`demand_agent/rules.py`, `SIGN_OFF`). Only "raise this series at the next model review" waits for a planner. The agent completes "keep" and "watch" itself. On the 14 reviewable series-months that is 6 that wait and 8 that complete.
- **No number and no verdict changed.** The rule reads the verdict; it does not help make it.
- **No field changed, so the contract is still version 1.** A completed review with an empty `sign_off` was always a valid task. What is new is that the agent produces one. The card's skill text says so.
- **Every ending frees the month.** A new request after a finished review opens a new review. The old one stays in the table as history.
- **A waiting review is replaced, in one transaction** (`taskstore/`, takeover). The old task becomes `CANCELED` ("Replaced by a newer review of the same series and month."), the claim passes to the new task, and the new task is stored. If the day is full, the message is a repeat, or a planner signs in the same instant, nothing is written and the waiting review is what it was.
- **A running review is never replaced.** The second request is refused with a pointer, as before. Two clicks never start two re-tests.
- **The page asks on purpose.** The sales assistant returns a review it knows unless the person pressed "Run again" (`again` on its own route, not in the A2A contract). To the agent, every request is a request.

**Why not another way.**

| Other way | Why we did not pick it |
|---|---|
| Sign automatically, as if a planner had approved | A signature nobody gave is a false record. The agent says what happened: it completed the review, and nobody signed. |
| Let the person who asked also sign | That removes the second pair of eyes from the one verdict that needs it. |
| No sign-off at all | A verdict that asks the planning team for a model review is a request to another team's people. Their yes or no belongs on the record. |
| Keep every review waiting | A person's signature on "nothing to do" teaches people to sign without reading. |
| Let the caller say which ending it wants | Then the sales side would decide when supply chain's people are asked. The rule belongs to the agent that owns the forecast. |
| A "run again" field in the A2A request | It would be a new contract version for something the agent can decide from its own table: is a review of this month running, waiting or finished? |
| Cancel the waiting review, then open the new one (two writes) | A full day or a crash between the two would destroy a waiting review and give nothing back. One transaction has no such gap. |
| Leave the waiting review and add a second one | The planner would see two reviews of one month with the same verdict, and could sign the stale one. |

## Limits
- The skill covers months that have a one-month-ahead backtest record: four months in today's store. A month outside that record is refused.
- The sales assistant is the only client we operate. The proof that others can call the agent is the SDK client and the test kit, not a second product.
- Both agents run in one AWS account. In a company the demand agent would sit in the supply-chain team's account. Here the boundary is identity: its own role, table, log group and address, and a token check on every call. The agents talk only over HTTPS with signed tokens, so moving the demand agent to another account changes where Terraform applies it, not the code.
- No streaming and no push notifications. The card says so.
- A review takes about 25 seconds on a warm worker and 45 from a cold start (dev, `release-873ad38`; on prod since 17 Dec 2026 with `release-13ecfc0`; before it, prod's one review took 43). Every model is re-tested on all 40 bottom series, because a level above the bottom is the sum of bottom forecasts. The page shows each step while it runs. At 3,008 MB Lambda gives the worker two CPUs. A larger setting gives more; whether this account allows one was not tried.
- Cancel is open to any caller with the request scope. The sales assistant does not offer it.
- A waiting review asked by the only demand planner cannot be signed. The asker may never sign. It happened on dev on 16 Dec 2026; a second planner signed. Since 17 Dec 2026 it blocks nothing: the verdict is on the page, and "Run again" replaces the waiting review. To see a signature, keep two planners, or let someone outside the group ask.
- A review run again on the same forecast store gives the same verdict and figures. The store changes once a month. "Run again" proves the review can be repeated; it is not a second opinion.

<details>
<summary>Exact rules</summary>

**Verdict.** For each model on the series, over every backtest origin and step: WAPE = sum of absolute errors / sum of absolute actuals. On the month itself, one month ahead: error = forecast − actual. `typical` = the median of the champion's one-month-ahead absolute percentage error on the other months. `best other` = the other model with the lowest WAPE. `gain` = 1 − WAPE(best other) / WAPE(champion).

- `re_evaluate` when `gain` is at least the promotion gate's margin (5%, `forecasting.config.GATE_MIN_WAPE_GAIN`).
- else `watch` when the miss is at least 2 times `typical`.
- else `keep`.

**Door rules.** Card: public. Open a review: scope `review.request` and a valid user token. Deliver a decision: scope `review.sign`, a user token in the group `demand-planner`, and a user who is not the requester. Read: scope `review.read`. A refused call changes nothing.

**Scopes** are on a Cognito resource server (`<name>-demand/review.request`, `.read`, `.sign`). The sales assistant asks for one scope per token.

**Spec and SDK versions.** A2A specification 1.0 (1.0.1 patch, 28 May 2026); `a2a-sdk` 1.4.1 (8 Dec 2026). The no-wait option is `configuration.returnImmediately`. Every request carries `A2A-Version: 1.0`.

</details>

## Amended 29 Dec 2026: a review asked by the tower

**The problem.** The Sales Control Tower ([ADR-0053](0053-sales-control-tower.md)) opens a case by itself and wants a review of the forecast. No person is signed in at that moment. Until now every request for a review had to carry a person's own token, so the door refused it (`no_user`).

**What we chose.** A second narrow scope, `review.request.tower`, only for a review that the tower asks for. A scope is one named right inside a token.

- The tower sends its own agent token with that scope, and no person's token. The door refuses the scope when a person's token comes with it.
- The review records the asker as `system:tower`. No user id may contain a colon, so nobody can sign in under that name.
- The scope opens a review and does nothing else. It cannot read, cancel or sign one.
- Every request that a person starts keeps both tokens, as today. The scope `review.request` alone still opens nothing.
- The endings do not change. "Raise this series at the next model review" still waits for a demand planner. The tower can never sign.
- The daily cap, the refusals and the rule "one running review for each series and month" hold for the tower too.
- The tower never replaces a review that waits for a planner. It reads that one.
- It also reads a review of the same series and month that was completed the same day. So replays of one month do not use up the 40 reviews a day.

**Why not another way.**

| Other way | Why we did not pick it |
|---|---|
| Make the person's token optional on `review.request` | Then the sales assistant could leave the person out of any request, by mistake or on purpose |
| Keep a person's token for the tower to use | The record would name somebody who asked for nothing, and a stored token can be stolen |
| A user account for the tower | It is a password to keep, for something that is not a person |
| Wait until a person opens the case | The review takes half a minute. It should be there when the person looks |

**What it cannot do.** The tower uses the sales assistant's own client, because the door trusts one client id. So the scope says which kind of request it is. It does not prove which of our functions sent it.

**Where it is.** The door: `demand_agent/door.py`. The caller: `agentic_reporting/core/demand_review/tower.py`. The agent card lists the scope as a second way to sign in for the review skill. The scope is in `infra/modules/app/demand.tf`. Tested offline over the real A2A messages (`tests/demand_agent/test_demand_tower.py`), and seen working on 29 Dec 2026, on dev ([the record](../runbooks/first_deploy_of_the_tower.md#record)) and on prod ([the record](../runbooks/prod_and_deploys.md#record-the-move-of-29-dec-2026)).
