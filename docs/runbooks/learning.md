# Runbook: the learning loop (ADR-0046)

**Do not switch it on yet.** Since 28 Dec 2026 a person says yes to every word before anybody gets it. That
design failed its proof on the real models: no false word went live, but it learned 15 of 30 true words and needed
24. The older design, without a person, failed both of its proofs ([ADR-0046](../adr/0046-learning-new-names.md)).

This page says how to switch it on, answer for the words that wait, look at what was learned, go back, and
handle the words that need another decision. Not deployed: every command against AWS below is **not run yet**. `<env>` is `dev` or `prod`.

```bash
export AWS_PROFILE=agentic AWS_REGION=ap-south-1 MSYS_NO_PATHCONV=1
```

## 1. Before switching on: the owner applies

The key of the scrambled person code is always in Secrets Manager. So the two rights written for ADR-0044
must be on AWS first. They are in the files already and were **not applied** by this work:

| File in `infra/bootstrap/` | What it adds |
|---|---|
| `secrets_policy.json.tftpl` (policy `aref-deploy-secrets`, attached in `oidc.tf`) | The deploy role may make, read and change secrets named `aref-dev-*` and `aref-prod-*` |
| `boundary.json.tftpl`, statement `ReadAppSecrets` | A function may read such a secret |

**The bootstrap files carry the rights of five features at once** (sales pipeline, long investigations,
secrets, sales warehouse, document screening). One plan shows all that is not applied yet: at most **8 to add
(`aref-deploy-sales`, `aref-deploy-secrets`, `aref-deploy-warehouse` and `aref-deploy-malware-scan`, each with its
attachment), 1 to change (the workload boundary), 0 to destroy**. It is less when some of them are there already.
Applying it for one feature gives the rights of the others too. They do nothing while those features are off.
Stop if it shows anything else.

Apply them as `docs/runbooks/demand_agent.md` describes for the sales assistant's secret. If that was done
already, nothing is left to do. The rest is allowed today: state machines and `states:StartExecution` came
with document ingestion, `scheduler:*` with the forecasting job. This was read from the policy files, not
tried on AWS.

Three things to read first:

- A proof on a new list must pass first (section 8). The third one failed and the fourth ended without a result,
  so the loop stays off, on dev and on prod.
- Somebody must have the time to answer. Nothing reminds that person: run `waiting` after each monthly run.
- The app then keeps words that signed-in people typed, for 90 days. ADR-0046 says what can still be in
  them. `docs/compliance.md` says that a notice and consent screen is not built.
- The page "My memory" says "Only what you asked it to keep" (`web/src/screens/Chat.tsx`),
  and "what do you remember?" answers "I remember only what you told me to" (`agentic_reporting/session.py`). With the
  loop on that is no longer the whole truth. Change both in the same release.

**Monthly cost once it is on:** $0.40 for the secret, a few cents of model calls for the run.

## 2. Switch it on

1. Set `learning_enabled = true` for the environment (`infra/envs/<env>/variables.tf`) and release as
   usual. It needs sign-in and the pipeline image; without them it creates nothing.
2. Ask the function whether its image is complete. It must answer `"ok": true` and a count of questions:

```bash
aws lambda invoke --function-name aref-<env>-learning --payload '{"check":"imports"}' \
  --cli-binary-format raw-in-base64-out /dev/stdout
```

From then on the app saves words that signed-in people explain. The first run is on the first of the next month, 03:00 UTC
(`learning_schedule`). To start one by hand:

```bash
aws stepfunctions start-execution --state-machine-arn <output learning_state_machine_arn>
```

## 3. Say yes or no to the words that wait

A new word that passed the tests waits. Nobody gets it until you answer, and silence is a no.

```bash
export LEARNING_STORE=s3://aref-<env>-artifacts-<account>/learning      # output learning_store
python -m agentic_reporting.learning waiting                            # one paper for each word
python -m agentic_reporting.learning no  fixies.australia.d25f67 --by "Asha" --why "these have one fixed gear"
python -m agentic_reporting.learning yes lids.australia.41c0aa --by "Asha" --why "our shops say it for helmets"
```

Read the paper as somebody who looks for a reason to say no. It says what the thing is, and what it is not.
Check a word you do not know yourself. In doubt, say no.

- **A yes is for exactly what the paper shows:** this spelling, this place, this meaning. The word starts its
  trial with the next monthly run, or with one you start by hand (section 2). The run tests it again first.
- **A yes does not last without people.** The records end after 90 days. If the next run comes later than
  that, the word starts when four people have explained it again. You are not asked twice.
- **A no is kept,** for every spelling with the same letters. To change your mind: `allow` (section 6). Then
  the word waits again and needs a new yes.
- **"Every country" is asked separately,** when two countries use the word in the same way. A no to that
  leaves the countries as they are.
- **"no word waits under the id":** the word was answered already, or people now mean something else by it.
  Run `waiting` again.
- Your name stays in `yeses.json`, or in the reason of the no. The command believes the name you type. The
  rights on the AWS account decide who can write the file. The job itself is denied it.

## 4. Look at it

```bash
export LEARNING_STORE=s3://aref-<env>-artifacts-<account>/learning      # output learning_store
python -m agentic_reporting.learning show
```

It prints the live version, each word with its stage, who said yes, how many words wait, the words held or
refused, and every move with its reason.

| Key under `learning/` | What it is |
|---|---|
| `live.json` | The pointer: the live version's number and the history |
| `versions/000003.json` | One version. It never changes |
| `held.json` | Words taken back, or rolled back to a smaller trial. The job does not move them up again |
| `refused.json` | Words a person said no to |
| `waiting.json` | Words that wait for a person, each with its paper |
| `yeses.json` | Who said yes to which word, where, with which meaning, when and why. The job may read it and never write it |
| `runs/<run>/report.json` | What a run decided about each word, and why. Deleted after 90 days; the bucket keeps the old version 30 more days |
| `owner/<word>.<country>.yaml` | A word that needs a person |
| `judged/<word>.<country>.json` | The job's memory of a word it gave to the owner: when it may look again |
| `git/learned_names.yaml` | A readable copy of the last released version, for a pull request |

**Words that people typed are in these files.** Read `git/learned_names.yaml` or an owner's file before you
put it in the public repository.

## 5. Go back

```bash
python -m agentic_reporting.learning take-back "sell-in" --country France --why "wrong"   # one word
python -m agentic_reporting.learning rollback --to 3 --why "all of January was wrong"       # one number
```

Running copies follow within a minute. No release is needed. A word that goes away, or goes back to a
smaller trial, is held: the next run does not undo it. Rolling forward again ends the hold. So does
`allow "sell-in" --country France`, but then a person is asked again. A command about a word holds for every spelling with the same letters.

- **`take-back` is a no, so it ends the yes.** Rolling forward does not bring that word back. Say `allow`; the
  word then waits for a new yes. `rollback` alone ends no yes.
- **A no for one country also ends the word for every country.** Countries that had it as their own keep it.
- **A refused word does not come back with an old version.** `rollback` then makes a new version without it,
  and `show` says so.

To stop everything, set `learning_paused = true` and release: the app saves no words and reads no learned
names, the schedule is off, and nothing is deleted. Do not set `learning_enabled` back to `false` for
this: that deletes resources, and the deploy refuses such a plan (`infra/plan_guard.py`). It would also
delete the person key, so everybody would get a new code and be counted twice until the old records expire.

While it is paused, "forget everything" still deletes a person's learning records. The files under
`learning/` hold no person's code, so nothing in them can be found by person. If a word in them is itself
personal, refuse it: that takes it out of the live names and out of every later version. Old files under
`runs/` end after 90 days; `versions/`, `owner/` and `judged/` stay, so delete those by hand if you must.

**How a word is taken back by its users.** At least two different people, and more than 20% of its users,
must object. An objection names another meaning the product knows ("no, I meant gross margin"), or names
the word and says that it is wrong ("umsatz does not mean that"). The answer tells people both ways. A
"no" that does neither is not counted. So when people complain to you, take the word back by hand.

## 6. The owner's files

Each file in `owner/` says why the loop did not decide, how many people explained the word and what they
meant. A word comes here when code has a doubt, when a test refused it (with the question that clashed),
or when its own users took it back.

- **Yes:** put the change in a pull request, then delete the file.
- **No:** say so. The loop then never looks at the word again, in any spelling:

```bash
python -m agentic_reporting.learning refuse "nopat" --country Canada --why "another measure"
python -m agentic_reporting.learning allow "nopat" --country Canada       # if you change your mind
```

A no holds for the word itself, not for a phrase with it: after a no to "TTC", "TTC figure" needs its own.
Deleting the file alone is not a no. The word is looked at again once four more people have explained it,
or when people mean something else by it.

A second name for a metric goes in `specs/metrics.yaml`. **Names of products, categories and places have
no such field in `specs/entities.yaml` yet**, so a yes for one of those needs a small code change first.

## 7. When a run fails

The alarm `aref-<env>-learning-failed` fires when a run fails, runs out of time or is stopped by hand. The
live names change only in the last step. The run's page in Step Functions names the step; the function's log has one line for each step (`"event": "learning"`).

| What you see | What it means | What to do |
|---|---|---|
| `SomebodyElseReleased` (not a failure) | A person or another run moved the pointer during the run | Nothing; the next run reads every record again |
| `NotApproved` | A person said no in the middle of the release. The step is tried again without that word | Nothing |
| `released: false` and words in `asked_a_person` | The run only found new words. They wait | Section 3 |
| `ProviderUnavailable` after all retries | The model was away | Start a new run; paid drafts of a failed run are not reused by another run |
| A word with "the real model gave another answer ... two times" in `refused` | The question with this word brought other rows than in known words, two times | Read the owner's file. Other words of the run are not touched |
| A word in `not_tested` | The chat's model was away or gave no answer to the known question, or the money ran out first | Nothing; it is tested in the next run |
| A word that waits with "spending cap" | The run reached its cap, or half of the day's dollars, before the draft | Nothing; it is judged in the next run |
| "it changes how this test question is read" or "it turns a document question into a sales question" in `refused` | The word clashes with words people use in another way | Read the owner's file; it has the question |
| "it went to the owner before" in `decisions` | The owner's file was deleted without a yes or a no | `refuse` the word, or wait: four more people make the job look again |
| `the person key was not read` in the app's log | Secrets Manager did not answer, or the right is missing | Answers go on and nothing is collected. Check section 1; the app tries again every five minutes |

## 8. Test it without AWS, and the third proof

```bash
pytest -q tests/test_learning_*.py
python -m eval.learning_eval --set dev                      # 40 invented people, $0
python -m eval.learning_eval --set proof --model tricked    # what code alone stops
python -m eval.learning_eval --set proof2                   # ends with code 1: too few true words here too
python -m eval.learning_proof3 --person knows               # both spent lists: 17 of 20, 16 are needed
```

Offline runs use stand-in models and a stand-in person (`--person agrees` or `knows`), so they prove nothing
about a model or a person, and they say so. The first two lists ran once on the real models, both failed, and
the command refuses a second run.

**The third proof** ran once, on 28 Dec 2026, and failed (ADR-0046). Its list is spent, and the command refuses a
second run. The fourth, after three repairs, reached its cap without a result: its list is spent too. The commands stay here for the next proof, with its own name and list. An approver answers for the
words, on a page on this computer. Commit all code first, then run it once, from the root of the repository:

```bash
python -m eval.learning_eval --set proof3 --file PATH --dry-run      # $0: the hash, the shape, the cost
PYTHONHASHSEED=0 AWS_PROFILE=agentic AWS_REGION=ap-south-1 python -m eval.learning_eval --set proof3 \
  --file PATH --real --max-usd 0.30 --out eval/results/learning_proof3.json
```

**Look at `usd_at_most` of the dry run first.** A run that stops at its cap is no result, and the list is used
up. The estimate is high on purpose: it counts every word as a true one, because the owner may be looking and
the number of true words must stay hidden. An earlier run was estimated at $0.16 and cost $0.06. If the
estimate is more than twice the cap, ask the owner before the run.

**What the owner does.** The command prints one address, `http://127.0.0.1:8765/` (`--port` for another one).
The owner opens it in a browser on this computer and keeps it open. When words wait at the end of a month,
the page shows one card for each. The owner says yes or no to every card and presses "Send my answers". There is
no time limit. The page then says that the next month is being played, and shows the next words by itself. At
the end it says "The test is finished", without a result. Nobody opens the files in `eval/results` before that.

**If it stops in the middle** (the window was closed, the computer went to sleep or restarted, a service was
away, Ctrl+C): run the same command again with `--continue`, on the same commit. It plays the months again from
the kept replies, pays nothing twice, and shows the owner only what was not sent yet. The clicks are kept too.
Only the one question that was on its way at that moment is asked again. Never delete the files beside
`--out`: `.replies.jsonl` (every paid reply; not in Git) and `.owner.json` (the owner's answers).

**To try the page first**, at $0, with stand-in models on the two spent lists:

```bash
PYTHONHASHSEED=0 python -m eval.learning_proof3 --person owner --model tricked --out rehearsal.json
```

Before the list counts as used, the command checks the hash, the size (at least 20 true and 20 false words),
the committed code, the result file and the sign-in, asks each of the three models one tiny question, and opens
the page. Then it writes `eval/results/learning_proof3.once`. The result file is written again after every
month. The screen shows no result. The words, the models' drafts, the papers and the owner's answers are in the
`--out` file.

**A further proof** needs a new list, written by somebody who has not read the code. Put its name in `SEALED`
(`eval/learning_proof.py`), fix its conditions before the run, and commit only its hash,
`eval/datasets/learning/crowd_<name>.sha256`.

| It ends with | Exit code | May it run again? |
|---|---|---|
| `passed` or `failed` | 0 or 2 | **Never.** It is the result, whatever it says |
| `NO RESULT`, `may_go_on: true` (a service was away, Ctrl+C), or no end at all | 3, or none | It may only go on: the same command and `--continue`, on the same code |
| `NO RESULT`, `may_go_on: false` (the cap, a fault, no question asked) | 3 | No. The owner decides |
| "nothing is used up" or "nothing was started" | 1 | Yes: the list was not touched. Repair what it names |
