# 37. One trace per question and per review: OpenTelemetry with the GenAI names, kept in CloudWatch

**Status:** decided 16 Dec 2026 (replaces ADR-0009, Langfuse). Built the same day; every claim below is tested offline against the real OpenTelemetry SDK. The trace address was tried from a laptop on 16 Dec 2026 (section "What was tried"). Not deployed yet: the section "Not proved yet" lists what the first dev release must show.

**In one line:** Every question and every forecast review is one trace: the plan, each agent, each tool, each check and each model call with its tokens and cost. The names are OpenTelemetry's standard GenAI names, both agents join one trace through the standard `traceparent` header, and the data stays in our own AWS account.

## The problem
The product has two agents on four functions, and one answer makes up to fourteen model calls on six threads.
Until now we had log lines with a trace id, the cost of each answer, and two alarms. One alarm watched a function that no longer serves the chat.
The tracing code of ADR-0009 sent spans to Langfuse. It was never switched on in the cloud: no key was ever set, and the package was in no deployed image.
So nobody could answer three plain questions without reading raw logs. Which step was slow? Which model call cost the most? Where did the review spend its half minute?

## What we chose

```mermaid
flowchart LR
    Q[A question or a review] --> S[Spans at the seams the code already has]
    S --> N[Standard GenAI names: invoke_agent, execute_tool, chat]
    N --> H[traceparent header: sales assistant to demand agent to its worker]
    H --> E{Where do spans go?}
    E -- log --> L[One JSON line per span in the function's own log group]
    E -- otlp --> X[CloudWatch's OTLP address, signed by the function's role]
    L --> C[CloudWatch]
    X --> C
    M[One metrics line per answer] --> C
    C --> A[Alarms on the functions that serve today]
```

1. **Spans at the seams the code already has.** The chat already reports each step to the page (`progress.stage`) and each agent's task (`progress.task`). Those two functions now open a span too. So the trace cannot drift from what the page shows, and no call site changed.
2. **Standard names.** An agent's work is `invoke_agent <agent>`. A tool is `execute_tool <tool>`: `governed_sql`, `document_search`, `graph_query`, the forecast tool the model picked, the demand agent's `backtest`. A model call is `chat <model>` with `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` and the provider. A check is a span of kind `guardrail`. A test compares our names with the installed conventions package.
3. **Cost is our own attribute.** The conventions have no cost field. `aref.cost_usd` is the number the provider already computed: the same one in the audit row and in the run record.
4. **One trace across two agents.** The sales assistant sends the W3C `traceparent` header with its A2A call. The demand agent's door opens its span under it, and hands its own span to the worker in the start event. The trace id is also the `trace_id` in the request body and in every log line of both agents.
5. **The door takes a trace only from a signed call.** The header is read after both tokens passed. An unsigned caller cannot attach spans to someone's trace, and cannot make us create one.
6. **No collector, no agent, no thread.** A function is frozen right after it answers, and the demand worker forks child processes. So spans are written when they end, or held and sent by the request before it returns, inside a time limit. Nothing runs in the background.
7. **Two routes, one switch.** `AR_TRACE_EXPORT=log` writes one JSON line per span to the function's own log group. It needs no permission the functions do not have. `AR_TRACE_EXPORT=otlp` sends OTLP/HTTP JSON to CloudWatch's trace address, signed with the function's role. Unset means off.
8. **No text by default.** Prompts, answers, questions and SQL stay out of spans unless `AR_TRACE_CONTENT=1`. Names, times, tokens, cost and check results are always there.
9. **Fail open.** A tracing fault is logged once and dropped. It never stops an answer and never hides the traced code's own error.
10. **Our own tracer provider.** It is private to `tracing.py` and never installed as the global one. No library starts emitting spans we did not design, and MLflow's own provider in the pipeline image is left alone.
11. **Four numbers per answer, from a log line.** `Answers`, `AnswerErrors`, `AnswerSeconds`, `AnswerCostUsd`, in CloudWatch's embedded metric format, with one dimension: the environment. The route and the status ride on the same line as plain fields, so a log query groups by them and they are not billed as metrics.
12. **Alarms on what serves today.** The chat API (function errors or a 5xx at the gateway), the stream, the demand agent's door, its worker, the pipeline, and questions near the daily cap.
13. **Hygiene in the same release.** Point-in-time recovery on all four tables. A dependency scan in its own workflow, so a new advisory never blocks a deploy. One small load test script.

### What one trace looks like

```
invoke_agent sales-assistant            the question (root)
  understand, measure                   code: names, dates, the two totals
  invoke_agent planner                  one model call: the plan
  invoke_agent sales        (thread)    execute_tool governed_sql, several times
  invoke_agent forecast     (thread)    execute_tool forecast_mcp
  invoke_agent documents    (thread)    execute_tool document_search, chat <model>, check
  invoke_agent planner                  the follow-up round
  invoke_agent writer                   chat <model>, then the number check
```

A review is one trace across three functions:

```
invoke_agent sales-assistant            the request to open a review (sales assistant)
  invoke_agent demand-planner  CLIENT   the A2A call, with the traceparent header
    invoke_agent demand-planner  SERVER the demand agent's door, after sign-in
      invoke_agent demand-planner  CONSUMER   the worker, started by the door
        data_hash                      check: the history is the forecast's history
        execute_tool backtest  x 8     one per model
        reproduce_forecast             check: it can reproduce its own forecast
        verdict                        by code
        note                           chat <model>, checked by code
```

An investigation and a review are two requests, so two traces. The review's root carries the investigation id. A planner's signature comes minutes later: its own trace, which names the task and the review's trace.

## Why CloudWatch and not a tracing product

| Other way | Why we did not pick it |
|---|---|
| **LangSmith** | Closed product. No region in India, and self-hosting is an Enterprise plan on Kubernetes with four data stores. Its best feature, automatic LangGraph traces, covers half our code: the chat and the demand agent are not LangGraph. It accepts OTLP, so our spans can go there later without code changes. |
| **Langfuse cloud** | Open source and good for prompt work, but no region in India, and a second place that holds our data and needs keys in every function. It also accepts OTLP. |
| **Langfuse self-hosted** | Free to run, but it needs two containers, Postgres, ClickHouse, Redis and a bucket, always on. That breaks the rule that the product costs about nothing when idle. |
| **The AWS collector as a Lambda layer** | Layers do not attach to container images, and five of our functions are images. It also adds a process to every cold start. |
| **The X-Ray SDK and daemon** | In maintenance mode; AWS's own direction is OpenTelemetry. |
| **Automatic instrumentation of the AWS SDK** | It sees model calls only: no agent, no tool, no check. It also uses older attribute names. |
| **The A2A SDK's own OpenTelemetry plugin** | Experimental, and it would trace the SDK's inner calls. We need one span at the door, after sign-in. The header is the standard one either way. |

What CloudWatch gives up, said plainly: no prompt playground, no dataset and experiment screens, no built-in human scoring. Our evals are code in the repo and run in CI, and the run record holds each investigation. If prompt work becomes a team's daily job, the same spans can be sent to Langfuse or LangSmith: that is what the standard buys.

## Is it serverless?
Yes. No server, no container, no database of ours. Spans and metrics ride on log lines or one signed HTTPS call. CloudWatch bills by data volume and by alarm, so an idle month costs the alarms only.

## What was tried (16 Dec 2026, from a laptop, profile of the build user)
- CloudWatch's trace address in Mumbai accepted our spans as **OTLP/HTTP JSON**, signed with SigV4 for the service `xray`: HTTP 200. So the function needs no protobuf package and no exporter library.
- It answered **HTTP 400** when the request named no log group: the account has "Transaction Search" switched off, and the address then stores spans only in a log group the caller names.
- With two headers naming a log group of ours, the spans were stored there. CloudWatch marked them itself as agent, model call and tool: it understands the GenAI names.
- Those stored spans did not appear as an X-Ray trace. The timeline picture needs Transaction Search, which is one setting for the whole account in the region.

## Not proved yet
- Nothing here has run on dev or prod. The first dev release runs the `log` route.
- Both agents' spans arriving as one trace **on Lambda** (in one process it is tested).
- How much the SDK adds to a cold start. It is loaded only when tracing is on.
- The `otlp` route from a function: the functions' roles may not call the trace address today. That permission, a dashboard and the two service-level objectives need a change to the deploy role's policy, which only the owner makes.
- The service-level targets. They will be set from a week of measured numbers, not chosen.

## What would change it
- A team doing daily prompt work would add Langfuse or LangSmith as a second destination for the same spans.
- If the conventions rename an attribute (they are still marked "development"), the names change in one file and one test says so.
- If CloudWatch's GenAI view proved too thin for day-to-day use, the `log` route already makes the trace readable with one log query.

## Files
`agentic_reporting/tracing.py` (the spans and the header), `trace_export.py` (the two routes), `metrics.py` (the four numbers), `progress.py` (the two seams), `demand_review/client.py` and `demand_agent/door.py`, `lambda_front.py`, `worker.py` (one trace across both agents), `infra/modules/app/observability.tf` and `alarms.tf`, `.github/workflows/scan.yml`, `infra/load_test.py`. Tests: `tests/test_tracing.py`, `test_investigate_tracing.py`, `test_demand_tracing.py`, `test_metrics.py`, `test_load_test.py`.
