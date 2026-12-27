# Runbook: the learning loop (ADR-0046)

How to switch it on, look at what was learned, go back, and handle the words that need a person.
Not deployed yet: every command against AWS below is **not run yet**. `<env>` is `dev` or `prod`.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. Before switching on: the owner applies

Nothing new. The deploy role and the workload boundary already allow what `learning.tf` makes: state
machines and `states:StartExecution` came with document ingestion, `scheduler:*` with the forecasting
job, and every name starts with `aref-<env>-`. This was read from the policy files, not tried on AWS.

One thing to read first: ADR-0046 says the proof run on the real models failed. The fault is fixed, but
no new proof was run. Decide on that before you switch it on in prod.

## 2. Switch it on

1. Set `learning_enabled = true` for the environment (`infra/envs/<env>/variables.tf`) and release as
   usual. It needs sign-in and the pipeline image; without them it creates nothing.
2. Ask the function whether its image is complete. It must answer `"ok": true` and a count of questions:

```bash
aws lambda invoke --function-name aref-<env>-learning --payload '{"check":"imports"}' \
  --cli-binary-format raw-in-base64-out /dev/stdout
```

From then on the app saves unknown words. The first run is on the first of the next month, 03:00 UTC
(`learning_schedule`). To start one by hand:

```bash
aws stepfunctions start-execution --state-machine-arn <output learning_state_machine_arn>
```

## 3. Look at it

```bash
export LEARNING_STORE=s3://aref-<env>-artifacts-<account>/learning      # output learning_store
python -m agentic_reporting.learning show
```

It prints the live version, each word with its stage, the words held back, and every move with its reason.

| Key under `learning/` | What it is |
|---|---|
| `live.json` | The pointer: the live version's number and the history |
| `versions/000003.json` | One version. It never changes |
| `held.json` | Words taken back. The job does not release them again |
| `runs/<run>/report.json` | What a run decided about each word, and why |
| `owner/<word>.<country>.yaml` | A word that needs a person |
| `git/learned_names.yaml` | A readable copy of the last released version, for a pull request |

## 4. Go back

```bash
python -m agentic_reporting.learning take-back "sell-out" --country France --why "wrong"   # one word
python -m agentic_reporting.learning rollback --to 3 --why "all of January was wrong"       # one number
```

Running copies follow within a minute. No release is needed. The words that go away are held, so the
next run does not bring them back; rolling forward again releases the hold.

To stop everything, set `learning_paused = true` and release: the app saves no words and reads no learned
names, the schedule is off, and nothing is deleted. Do not set `learning_enabled` back to `false` for
this: that deletes resources, and the deploy refuses such a plan (`infra/plan_guard.py`). It would also
delete the person key, so everybody would get a new code and be counted twice until the old records expire.

While it is paused, "forget everything" does not reach the learning records. They end by themselves after 90 days.

## 5. The owner's files

Each file in `owner/` says why the loop did not decide, how many people used the word and what they meant.
Put the change in a pull request, or delete the file. While the file is there the loop leaves the word
alone; when it is gone the word is counted again.

A second name for a metric goes in `specs/metrics.yaml`. **Names of products, categories and places have
no such field in `specs/entities.yaml` yet**, so a yes for one of those needs a small code change first.

## 6. When a run fails

The alarm `aref-<env>-learning-failed` fires. The live names did not change. The run's page in Step
Functions names the step; the function's log has one line for each step (`"event": "learning"`).

| What you see | What it means | What to do |
|---|---|---|
| `SomebodyElseReleased` (not a failure) | A person or another run moved the pointer during the run | Nothing; the next run reads every record again |
| `ProviderUnavailable` after all retries | The model was away | Start a new run; paid drafts of a failed run are not reused by another run |
| Many words with `with the new words this answer changed` in `refused` | One of the 10 paid questions got another answer, so the whole run released nothing | Look at that question. A model that answers the same question in two ways also causes this |
| A word waits with "spending cap" | The run or the day reached its dollar cap | Nothing; it is judged in the next run |

## 7. Test it without AWS

```bash
pytest -q tests/test_learning_*.py
python -m eval.learning_eval --set dev                      # 40 invented people, $0
python -m eval.learning_eval --set proof --model tricked    # what code alone stops
```

The proof crowd ran once on the real models and failed. The command refuses a second run
(`eval/results/learning_proof.once`).
