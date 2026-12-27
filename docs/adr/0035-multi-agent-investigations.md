# 35. "Why did it change?" is answered by several agents, and code owns every number

**In one line:** On the same questions and the same model, one agent holding every tool was right in 35 of 48 answers at 2 cents each; four specialists whose numbers are computed by code were right in 47 of 48 at under 1 cent. A model planner added nothing we could measure over code that tries every split, so since 27 Dec 2026 code goes first and the planner is asked only when no part of any split stands out.

## The problem
The chat answers one question with one route: one query, or one tool, or one document search.
A question such as "Why did total sales fall in December 2013?" needs several kinds of evidence at once: where the change happened, whether it was expected, what was recorded at the same time, and what belongs to the part that moved.
Before this change the product answered every such question with "not understood".
One model holding every tool in one loop is the obvious fix. We built it as a control and measured it (arm B below).

## What we chose

*This section is the design of 15 and 16 Dec 2026. What runs now is in "Code first" below; this design is still there as mode `always`.*

```mermaid
flowchart LR
    Q[Question] --> G[Gate: code]
    G --> M[Measure: code]
    M --> P[Planner: model, typed plan]
    M --> X[Standard splits: code, no model]
    X --> C
    P --> S[Sales analyst]
    P --> F[Forecast check]
    P --> D[Documents]
    P --> R[Relationships]
    S --> C[Checker: code]
    F --> C
    D --> C
    R --> C
    C -->|one more round, at most| P
    C --> W[Writer: model, checked by code]
    W --> A[Answer + run record]
```

- **A code gate decides, with no model call.** A why-word plus one governed metric plus two periods starts an investigation. A target question is refused (the data holds no targets). A word with two meanings is asked about. Everything else keeps the old route.
- **Code measures first.** Both period totals, the change, how complete each period's data is, and a like-for-like figure when a source is missing for part of a period.
- **Code runs the standard splits first, in every plan.** One sales task of its own splits the change the first three standard ways the question allows (channel, product category, sales territory group), with no model call. It is marked "added by the playbook rule". A slow or failed model call cannot lose it. Added on 16 Dec 2026, after the measurement (see below).
- **A planner writes a typed plan on top.** At most 5 tasks in round 1 (6 with code's own), each naming one agent and one ask. Code validates it, repairs it once, and falls back to a standard plan.
- **Four specialists run at the same time**, each with its own tools, its own check and its own budget:
  - **Sales analyst.** The model picks further cuts and the drill-downs from a typed list. It is told which splits code already measures, and a repeat is skipped. It may drill into the biggest mover of any round-1 split. Code compiles the SQL for each period and computes every share. No model writes SQL here.
  - **Forecast check.** A tool call over MCP, no model. It says inside or outside the 80% band.
  - **Documents.** Code pre-selects promotions and data notes by date and channel. The governed document route picks which to cite.
  - **Relationships.** Text-to-Cypher on the knowledge graph. Names only, no numbers.
- **A second round, at most one.** The planner reads the checked findings and may drill into the biggest mover. The playbook adds three minimum tasks by code if the model leaves them out: a document search for the top movers, the members of the biggest mover from the graph, and a split of the biggest mover by promotion type when a promotion ran in the period.
- **A code checker reads every finding against its rows.** The writer's summary is then checked three ways: every number, no cause word, and every figure next to the name it belongs to. One repair, then code-written lines.
- **The answer never states a cause.** It says what changed, where, what happened at the same time, and whether it was expected. It opens with a headline written by code. When the actual can be compared with the forecast band, it ends with the forecast verdict, also written by code.
- **The playbook is a skill.** `skills/investigate-a-change/` holds the agent catalogue, the standard plans, the prompts, the caps and the forbidden cause words. Code loads and validates it at start-up.
- **Hard caps.** 6 tasks a round, 2 rounds, 16 model calls, $0.02, 15 s a task, 75 s in all, 60 investigations a day. A run that hits a cap gives a partial answer that names what did not finish.
- **The page sees the work.** The stream sends the standard AG-UI sub-agent events and a state snapshot after the plan and after each finding. A client that does not ask for progress gets exactly the old stream.
- **Two switches.** `INVESTIGATE_ENABLED` off means the product as it was. Only the two streaming routes can start an investigation.

## What it showed

First run, 15 Dec 2026, registered before it ran. The product in this table had no code-run standard splits yet: the planner and the analyst's model chose every split. Real models on Bedrock in ap-south-1, DeepSeek V3.2 for every arm's decisions. Labels are given by code, from reference numbers that come from SQL.

**Arms.** A: the product with investigations off. B: one agent with all four tools in one loop, the same playbook text and the same caps. C: the product. D: the product with the fixed standard plan only (no planner, no model picks, no model follow-up; the same writer).

| 16 development questions x 3 (A once) | A off | B one agent | C the product | D fixed plan |
|---|---|---|---|---|
| Answers | 16 | 48 | 48 | 48 |
| **Right** | 4 | 35 | **47** | **48** |
| Missed a driver | 0 | 2 | 1 | 0 |
| Wrong number | 0 | 6 | 0 | 0 |
| Stated a cause with no source | 0 | 5 | 0 | 0 |
| Did not answer | 12 | 0 | 0 | 0 |
| Answered, should refuse | 0 | 0 | 0 | 0 |
| Mean cost per answer | $0 | $0.0204 | $0.0073 | $0.0019 |
| Mean input tokens | 0 | 27,464 | 10,481 | 4,291 |
| Mean model calls | – | 8.0 | 9.6 | 4.0 |
| Time, p50 / p95 | 0.0 / 0.1 s | 7.5 / 30.7 s | 8.2 / 27.1 s | 3.9 / 12.4 s |
| A cap forced the answer | – | 29 of 36 | 0 | 0 |

- **Specialists against one agent (C against B).** Right answers 35 to 47 of 48. The single agent stated a cause five times and wrote two numbers its rows do not hold. It used 2.6 times the input tokens, because its one context keeps growing. It reached 75% of the cost cap in 29 of 36 answers.
- **Four of B's six wrong numbers are true figures our checker misread** (a lost sign, a rounding, a date). Counting those as right, B is 39 of 48, still below C.
- **Planner against fixed plan (C against D).** No gain. D was right 48 of 48 at about a quarter of C's cost and twice its speed. C's one miss was a planner choice: it ran no channel cut on a total-sales question.
- **Held-out set, run once (8 questions x 3).** Right: B 14, C 18, D 18 of 24. All six of C's and D's other answers are two questions the code gate declines (see the limits). No arm answered a question it should refuse, on either set.

## What we changed after the measurement (16 Dec 2026)

The planner's one miss was not noise. Two more runs of the product on the same 16 development questions gave the same kind of miss: 3 answers in 144 named no channel, because the planner's ask was narrow ("across product categories") and the analyst's model picked no channel split. The fixed plan never misses it. Once in those 144 answers a model call in the analyst passed its 15 seconds and the answer lost every split.

**Decision (Hemant, 16 Dec 2026): the standard splits are code's job; the planner and the analyst's model add to them.** The planner stays in the product. The fixed plan is not made the default.

| 16 development questions x 3 | C first run | C second run | C third run | **C with the code minimum** | D first run | D with the code minimum |
|---|---|---|---|---|---|---|
| Product code at commit | `a7d58b7` | `805d2df` | `0377bfa` | **`3ed2117`** | `a7d58b7` | `3ed2117` |
| **Right, of 48** | 47 | 46 | 46 | **48** | 48 | 48 |
| Missed a driver | 1 | 1 | 2 | 0 | 0 | 0 |
| Wrong number | 0 | 1 | 0 | 0 | 0 | 0 |
| Driver named in the text, of 39 | 34 | 33 | 34 | 38 | 37 | 39 |
| Mean cost per answer | $0.0073 | $0.0071 | $0.0072 | $0.0084 | $0.0019 | $0.0019 |
| Mean input tokens | 10,481 | 10,187 | 10,366 | 11,901 | 4,291 | 4,285 |
| Mean model calls | 9.6 | 9.3 | 9.3 | 9.8 | 4.0 | 4.0 |
| Time, p50 / p95 | 8.2 / 27.1 s | 8.0 / 19.2 s | 7.7 / 13.6 s | 7.7 / 25.5 s | 3.9 / 12.4 s | 3.4 / 8.0 s |

- **What the rule bought.** No missed driver in 48 answers, and the driver is named in the answer's own text in 38 of 39 cases, up from 34. The code task was present in all 72 runs of C and D, and no split was measured twice.
- **What it cost.** About $0.0012 more per answer (16%): the writer reads more findings. No cap value changed.
- **The one wrong number in the second run** was the 15-second timeout described above. With the code minimum, that run would have kept its three standard splits.
- **How to read 48 of 48.** The rule was written after seeing these misses and measured on the same development questions. It shows the rule does what it says. It is not a fresh test: the held-out questions were run once, before the change, and were not run again.
- **The planner is still unproven as a planner.** It now cannot do worse than the fixed plan on a standard driver, and it costs about four times as much. What it adds (further splits, drill-downs, which agents to ask) is not measured by this question set. The next measurement uses questions whose drivers lie off the standard splits, with fresh held-out questions. (Done on 27 Dec 2026 for the development questions: 13 of 21 right against 1 of 21 for the fixed plan; see [the evidence](../evidence/multi_agent_value.md).)

The second and third runs also carry three wording fixes made on 16 Dec 2026, none of which changes a label: the forecast band's level ("80%") is a fact read from the forecasting config, so a true sentence naming it passes the number check; the forecast verdict is a code-written line; and every wording of "moved the other way" is checked against the part it is said of, not only those exact words.

## Code first (27 Dec 2026)

**Decision (Hemant, 27 Dec 2026): code measures every split; the planner is asked only when none stands out.** This replaces the decision of 16 Dec that the planner stays on every question.

```mermaid
flowchart LR
    M[Measure: code] --> E[Every split, forecast, documents: code]
    E --> O{Does a part stand out?}
    O -->|yes| K[Code picks round 2]
    O -->|no| P[Planner picks round 2: model]
    K --> W[Check, then write]
    P --> W
```

- **Why.** On harder questions the planner missed the driver in 8 of 21 answers, each time because nobody had measured the right split. One split is one SQL query, and all of them took 0.1 to 0.5 s.
- **Stands out** means: at least half of the whole change, and a quarter of it ahead of the next part. "No Discount" never counts, because it is every normal sale.
- **What the page shows.** The standard splits, and each other split where a part stands out. One line says why the planner was or was not asked.
- **What it bought.** Held-out harder questions, run once: 21 of 21 right against 15 of 21 with the planner on every question, at about a fifth of the cost. Standard questions: the same as the fixed plan.
- **What it does not show.** Those questions were chosen by the same rule, so the score is close to true by design. The planner's own round is hardly tested: no part stands out in about 4% of the changes in the sample data. [The numbers and their limits](../evidence/multi_agent_value.md).
- **Why not a rule on the standard splits alone.** In all 7 harder development questions a standard split already looked complete, so such a rule would skip the planner exactly when it is needed.
- **The way back.** `planner_mode = "always"` in Terraform.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| One agent with all the tools in one loop | Measured (arm B): 35 right of 48 against 47, five stated causes, 2.8 times the cost. |
| A fixed plan, no planner | Measured (arm D): as good as the planner on this set, at a quarter of the cost. It misses a driver that lies off its three splits: 1 right of 21 on harder questions. Code first keeps its shape and measures every split. |
| Let the model write the SQL, as the chat's query route does | The spike caught a wrong join that passed every guard and returned wrong numbers. Here code compiles each query from a typed ask. |
| A hand-off supervisor or a swarm | Hand-offs run in series and add a model call per hop. These tasks are independent, so they fan out. |
| A second framework (CrewAI, AutoGen) | LangGraph is already the report orchestrator. `StateGraph` with `Send` gives parallel fan-out and typed state. |
| A2A between the four specialists | They share one owner, one deployment and one trust boundary. A protocol there adds cost and no value. |
| Checkpoints, as reports have | A run lasts seconds inside one request and never waits for a person. Its run record is the durable trace. Checkpoints stay where a run pauses for a person. |
| Step Functions for the fan-out | The run is seconds long and lives inside one request. |
| A model as the judge of the answer | Every claim here is arithmetic or a citation, so code checks it (ADR-0002). |

## What it costs us
- **More tables on the page.** A question can show up to seven splits, and the summary names only some of them.
- **It is one deployment.** The four specialists are agents in the sense that each has a decision, tools, a check and a budget. They are not separate services. We say so.
- **It finds where and when, never why.** A reader who wants a cause gets evidence and no verdict. That is the design, and it limits the answer.
- **A second model.** The planner, the follow-up, the analyst's picks and the summary use `PLANNER_MODEL` (DeepSeek V3.2). The documents agent keeps the chat model and the relationships agent keeps the graph route's models. In the planner trial Gemma 3 12B got 17% of plans fully right and DeepSeek V3.2 73%.
- **The playbook is one more governed file set.** A change to a prompt or a cap is a reviewed change with its own changelog.

<details>
<summary>Exact rules and numbers</summary>

**Run.** `python -m eval.investigate_eval --split dev --arms BCD --repeats 3` (A once), then `--split heldout --arms ABCD --repeats 3`, with `NEPTUNE_GRAPH_ID` set and a copy of the production forecast store. Product code at commit `a7d58b7` for the first run; the commits up to `470a6f2` change only the web page, the docs, the eval and its tests. Results: `eval/results/investigate_eval_2026-12-15.json` (every answer, its label and evidence, timing, cost, arm B's traces, the commit of each run). About $1.50 for the final runs, $2.35 in all. No throttled call in any answer.

**Runs of 16 Dec 2026** (development questions only, `--split dev --repeats 3`, the same models, graph and forecast store copy): arm C at `805d2df` (`eval/results/investigate_eval_2026-12-16_arm_c_dev_805d2df.json`), arm C at `0377bfa` (`..._arm_c_dev_0377bfa.json`), arms C and D at `3ed2117` (`..._arms_cd_dev_3ed2117.json`). About $0.89 for the three. The held-out table below is the first run's, at `a7d58b7`. Evidence page: [multi_agent_value.md](../evidence/multi_agent_value.md).

**Held-out set, 24 answers per arm:**

| | A off | B one agent | C the product | D fixed plan |
|---|---|---|---|---|
| Right | 3 | 14 | 18 | 18 |
| Missed a driver | 0 | 2 | 0 | 0 |
| Wrong number (both are the checker's sign reading) | 0 | 2 | 0 | 0 |
| Did not answer | 21 | 6 | 6 | 6 |
| Mean cost per answer | $0 | $0.0148 | $0.0049 | $0.0011 |
| Time, p50 | 0.0 s | 6.6 s | 7.4 s | 2.7 s |

**Recorded beside the labels, not part of them.** The product's own checker passed C's and D's final text in every answer (36 of 36 on the development set) and B's in 17 of 36. The name-and-figure check passed C and D 36 of 36 and B 34 of 36. C's plan came from the planner in all 36 answers. C's summary was model-written in 33 and code lines in 3; D's in 30 and 6.

**What arm B was given.** The same gate and scope, the same model, the same playbook text (agent catalogue, planning rules, cut and drill prompts, writer rules with the forbidden words), the product's own tools (compiled cuts with drill-down, the forecast check, the documents specialist, the graph specialist) and the same caps. Its text was not repaired; the product's checker verdict on it was only recorded. Its prompt and tools for one case are stored in the results file.

**Leaning towards the arms.** "Missed a driver" is lenient: a driver that appears only in a finding's table counts as named. C named the driver in its text in 34 of 39 cases, D in 37, B in 36.

**The product's caps** (`skills/investigate-a-change/rules.yaml`): 6 tasks a round (one of round 1's is code's own, so the planner plans at most 5), 2 rounds, 16 model calls, $0.02, 15 s a task, the writer starts by 60 s, a hard stop at 75 s, 60 investigations a day, 4 follow-up tasks, 3 cuts and 2 drill-downs a task, 3 summary sentences. The call cap was 14 until the day of the run; real runs use 8 to 13 calls.

**Limits.**
- 24 questions, drafted by Claude and reviewed by Hemant. Three draft answers were corrected from the reference SQL before any product run. The product was developed against the 16 development questions.
- **The set cannot separate a planner from a fixed plan** (every required driver lies on a standard cut). That is a fault of the set, found by the run.
- **Two held-out outcomes were known before the run.** A harness-proving run in fake mode once covered all 24 cases. It showed two outcomes that code decides alone, the same in every arm: h05 is declined by the gate (reseller data ends on 29 November 2013, and the answer says so) and h08 is not understood (the injected words fail the gate). Nothing was changed because of them. The held-out set therefore tests five answerable questions and one that must be refused.
- The injection cases are instructions placed in the question. An instruction planted inside a document is not in this set. The red-team build covers it.
- Small samples: a difference of one or two answers is within noise.
- The code minimum was added after the first run and measured on the development questions it was built from. The held-out questions were not run on it.
- The labels check numbers, drivers, cause words, data notes and refusals. They do not check whether a share is quoted on the right base, or whether a named promotion is the right one.
- One model for the decisions. One forecast store (six months of history, June to November 2013), one graph (the dev graph). The question reader was off. The runs called the chat core in-process, not through the stream.

</details>
