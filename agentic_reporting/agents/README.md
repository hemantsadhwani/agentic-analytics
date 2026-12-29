# The agents

An **agent** here is software where a model decides something or writes something, inside limits that code sets.
Each has one folder, and the folder holds all of it.

| Agent | What it does | Starts when |
|---|---|---|
| [`sales_chat/`](sales_chat/README.md) | Answers a question about sales | a person asks |
| [`report/`](report/README.md) | Drafts a business review, then stops for an approver | a person starts a run |
| [`investigation/`](investigation/README.md) | Explains why a number changed: a planner and four specialists | a person asks "why", or a case needs it |
| [`action/`](action/README.md) | Drafts one ticket for a case, and opens it after a yes | a case has a finding |
| [`improvement/`](improvement/README.md) | Turns recorded failures into a test and a proposed fix | every Monday, or by hand |
| [`../../demand_agent/`](../../demand_agent/README.md) | Reviews a forecast. Another team's agent, deployed on its own | the page or the control tower asks over A2A |

`action/` is on dev since 29 Dec 2026, not on prod. The AWS half of `improvement/` is on dev too, and has never run.

## What every folder has
| File or folder | What it is |
|---|---|
| `agent.yaml` | The agent's page of facts: job, owner, pattern, models, prompts, tools, limits, tests, and who it talks to |
| `prompts/*.md` | Each text a model is given, one file for each. The text's hash is on the trace of the text calls made with it |
| `evals/gate.json` | The questions the release gate asks before prod, or the name of the eval that measures the agent instead |
| `README.md` | Where to start reading |

## To add or change an agent
1. Copy [`docs/guide/agent_yaml_template.yaml`](../../docs/guide/agent_yaml_template.yaml). It explains each field.
2. Put each prompt into its own file. `core/prompts.py` loads it: `prompts.load("action", "ticket")`.
3. Write its gate questions, and its offline eval in `eval/`.
4. Run `python -m agentic_reporting.core.release_record`. CI fails when the committed record is out of date.

Which pattern fits which job: [ADR-0045](../../docs/adr/0045-which-agent-pattern-for-which-job.md). How agents talk to each other:
[ADR-0054](../../docs/adr/0054-how-the-agents-talk.md).
