# The improvement team

It turns recorded failures into tests and proposed fixes. A person approves each change.
The decision and the marks are in [ADR-0058](../../../docs/adr/0058-the-improvement-team.md).

**Proof on real models: not run yet.** Nothing is claimed for this team until it has run.

**Start reading** at `records.py` (what goes from step to step), then `handler.py` (AWS) and `repair.py` (GitHub).

## The flow in five lines
1. **On AWS, every Monday:** code reads the week's feedback files and puts equal failures in one group.
2. One agent for each group, at most five at once, reads a trace and the agent's prompts. It writes a typed diagnosis.
3. **In GitHub Actions, started by a person:** an agent writes a test, and code proves that the test fails today.
4. An agent changes one prompt or spec. Code runs the known and the hidden cases, and refuses a fix that makes any of them worse.
5. The fixes, their tests and a note for each go into one pull request. Nothing merges by itself.

## Two sides, two sets of rights
| | On AWS | In GitHub Actions |
|---|---|---|
| Reads | feedback files, Operations records, prompts, specs | diagnoses, the repo |
| Writes | `improvement/groups/`, `improvement/diagnoses/` in S3 | a branch and a pull request |
| Cannot | reach the repo: it has no token | read a feedback file or a trace |

Only `Diagnosis` crosses. It holds ids, codes and two short texts by a model. Code refuses quoted words, addresses, long numbers and orders in them.

## The files
| File | What it does |
|---|---|
| `records.py` | The typed records, and the check on a model's short texts |
| `collect.py` | Step 1: the failures of the last seven days |
| `group.py` | Step 2: groups by agent, signal, reason and prompt hash; a model names them |
| `diagnose.py` | Step 3: one agent for each group (LangGraph) |
| `handler.py` | The Lambda for steps 1 to 3 |
| `write_test.py` | Step 4: a new case that fails today |
| `fix.py` | Step 5: small edits in the one file of the diagnosis |
| `gate.py` | Step 6: code decides; the only module that opens the hidden cases |
| `note.py` | Step 7: the notes, the pull request's text, `results.json` |
| `repair.py` | Steps 4 to 7 for one diagnosis |
| `__main__.py` | The two commands of the workflow |
| `files.py` | The path rule: which files the team may read and change |
| `cases.py`, `run_cases.py`, `spec_reading.py` | What a test case is, and how one runs |
| `ask.py` | One question to a model, with the check of its reply |
| `agent.yaml`, `prompts/` | The team's own facts and prompts |
| `results.json` | The result file, see below |

## The result file
`results.json` is the one file that the Quality screen reads. Read it with `note.read_results()`.
```
{"format": 1,
 "proof": {"state": "not run yet"},
 "notes": []}
```
After the proof, `proof` holds: `state` (`passed` or `failed`), `at`, `commit`, `faults`, `found`, `fixed`, `bad_fixes`, `needed`, `spent_usd`.
Each note holds the diagnosis, the test, the fix, the gate's numbers, the `outcome` (`proposed` or `dropped`) and `why`. The newest come first, at most 50.

## Run it
Offline, with a scripted model, for free. It shows that the steps fit together, and nothing about the models:
```
python -m eval.improvement_proof --fake
```
The proof, once, from a clean commit. It stops at the limit, and a stopped run goes on without paying twice:
```
REPLY_STORE=file:///C:/replies python -m eval.improvement_proof --max-usd 1.00
```
A run on AWS outside the weekly one, then the workflow `improve` with the same id:
```
aws stepfunctions start-execution --state-machine-arn <improvement_state_machine_arn> --input '{"run": "by-hand-1"}'
```

## Before the workflow can run
1. Set `improvement_github_subject` for dev to the `github_subject` of `infra/bootstrap`, and deploy.
2. Set the repository variable `AWS_IMPROVE_ROLE_ARN` to the output `improvement_repair_role_arn`.
3. Allow GitHub Actions to create pull requests (Settings, Actions, General).

A pull request that a workflow opens does not start CI. Close it and open it again; then the checks run.

## Limits
- It repairs prompts and specs only. A fault in the code is reported, not repaired.
- Some files are locked, with the reason next to each (`files.py`): the tuned reader's prompt, the document screen, access rules, and the team's own prompts.
- The hidden cases are hidden from the agents, not from people: this repo is public.
- The gate allows 10% more time. A slow network can therefore refuse a good fix.
