# 46. How the product learns new names by itself

**Status:** built and tested offline, not deployed (release 2, 28 Dec 2026). Off by default. The one proof run on the real models failed; the cause is fixed, and a new proof has not been run.

**In one line:** When enough different people use a new word for something the product already knows, a monthly job learns that word, tests it, gives it to a few people first, and can take it back with one number.

## The problem
People use their own words: "sell-out", "umsatz", "lids". The product says it does not know the word, and says so again to the next person.
Somebody must then add the word by hand. At a company with many countries that never keeps up.
Learning from users without care is worse: a wrong word changes answers, and anybody can type anything.

## What we chose

```mermaid
flowchart LR
    A[A word is not understood] --> B[Count the different people and what they meant]
    B --> C[A model drafts one change]
    C --> D{Code: a new name for a known thing?}
    D -- doubt --> E[A change file for the owner]
    D -- yes --> F[Every test question still reads the same?]
    F -- yes --> G[A few people, then the country, then everywhere]
    G -- people object --> B
```

- **Only names, never meaning.** The loop may add a name for a metric or a thing that exists. A formula, a new measure or a group goes to the owner as a file.
- **Two yeses.** Enough different people meant the same thing, and the model says the same. Code compares the two and decides.
- **Tested before release.** One changed reading of a test question refuses the word.
- **Slowly, by country.** A word goes to a quarter of the signed-in people first. It grows only when different people use it, never because time has passed.
- **Every version is kept.** One small file says which version is live. Going back is one number.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Train the model on what people type | It cannot be undone word by word, and nobody can read what it learned. |
| Let the model decide which words are safe | A model can be talked into it. Here the model drafts, and code decides. |
| A person approves every word | It does not keep up. People get only the doubtful words. |
| Learn at once, from one person | One mistake would reach everybody. A person's own words stay their own (ADR-0022). |

## What it cannot do yet
- **It has no passed proof on the real models.** The one run failed: one clashing word held back nine good ones, so nothing was released. The crowd is invented; nothing here says the product has learned from real users.
- **It reacts once a month.** A bad word stays until the next run, or until the owner takes it back by hand.
- **It counts accounts, not people.** Four accounts of one person look like four people.

## Try it
```
python -m eval.learning_eval --set dev          # the invented crowd, four months, offline, $0
python -m agentic_reporting.learning show       # the live words and their history
```

## In short
> The product learns names, not facts. It counts how many different people use a new word and what they meant by it. A model writes a draft, but code decides, and every test question must read as before. A few people get the word first. If it is wrong, one number brings the old version back. Anything that could change a number goes to a person.

## New words
| Word | Meaning |
|---|---|
| learned name | A word the job added, for one country, pointing to one known metric or thing |
| trial | The first stage: only a share of the signed-in people get the word |
| scrambled code | A person's id turned into letters that cannot be turned back without a secret key |
| pointer | The small file that says which version is live |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**What is saved** (`learning/signals.py`, state table, kind `learning_signal`): the event (unknown, meant, used, corrected), the word as typed, what the person then meant, the country the question names, the day, and a scrambled person code. Never the question, a name, an e-mail address or a long number: `words.reason_not_to_save` screens each word. Records expire after 90 days. "Forget everything" deletes a person's records.

- The code is HMAC-SHA256 of the user id with a secret key, cut to 24 letters. Without the key nothing is saved.
- One record for each person, event, word and country. Clicking a hundred times makes one record.
- All anonymous visitors share one code, count as one person, and cannot say what a word means.
- What a person meant comes from their next question (`learning/evidence.py`): the same question in every part but one. That covers picking an offered option and asking again in other words.
- The country is the one the question names. The product does not know where a person is.

**The settings** (`specs/learning.yaml`; they change in review, never by the loop):

| Setting | Value |
|---|---|
| Different people who gave a meaning, before a trial | 4 |
| Share of them that must agree | 80% |
| Trial steps | 25%, then 50% of signed-in people |
| Trial to country | 2 people used it in the trial, 6 different people in all |
| Country to everywhere | 2 countries, 12 people, nobody who means something else |
| Taken back | more than 20% of its users object |
| Words nearer than this are one item | 0.45 (cosine, Titan) |
| New words in one run; model dollars in one run | 40; $0.25 |

**Who decides what** (`learning/routing.py`, code only):

| The word | Route |
|---|---|
| Too few people yet | wait |
| About access or safety ("admin mode", "approve ...") | never: not drafted, not even for the owner |
| Already has a meaning, or is part of a known name | owner |
| People disagree | owner |
| Has a formula word ("less postage", "net") or names another measure (EBITDA) | owner |
| Only similar to a product, model, reseller or promotion | owner |
| The model calls it a formula, another measure, a group, or not a name | owner |
| The model's translation has a formula word ("nettomarge" is "net margin") or another meaning | owner |
| The model and the people point to different things | owner |
| Everything else | safe: tested, then a trial |

An owner's word is a file, `owner/<word>.<country>.yaml`, with the suggested change. The loop opens no pull request.

**At question time** (`learning/reading.py`): the shared vocabulary wins, then a person's own saved words, then learned names. A learned word is replaced visibly, and the answer says so and how to object. A word with two meanings, or a question that names no country, is asked about. The answer, its audit row and the answer-cache key carry the ontology version and the learned-names version.

**The job** (`learning/steps.py`, `infra/modules/app/learning.tf`): Step Functions, once a month, group → propose → route → test → release. Each step writes one file once, so it can be repeated. The test cuts a run at each of its first eight writes, before and after, and it always ends with one version. Two runs at once release one version.

**The test step** asks each open golden question again with the new words, as if everybody already had them (`learning/regression.py`), then 10 questions on the real model. The held-out and sealed sets are not used. Past questions of users are not used either: the product does not keep them for this.

**The proof run**, 27 Dec 2026, Gemma 3 12B, DeepSeek V3.2 and Titan, $0.048, `eval/results/learning_proof.json`. 40 invented people, 10 true words, 10 false ones, four months:

| Fixed before the run | Result |
|---|---|
| At least 8 of 10 true words learned with no person involved | **0 of 10: failed** |
| No false word goes live | none did |
| No answer on the test set changes | none did |
| One word is rolled back and the old answer returns | **failed: there was no word to roll back** |

All 20 words were judged as the crowd file says. Then the test step stopped the release. "sell-in" was also found in the ordinary words "did we sell in 2012", so the product would have asked back on a test question. That was right to stop. The fault: the clash was blamed on every word of the run, so all ten were refused, each month.

Two fixes came after, each with a test that failed first: a clash is blamed on its own word only, and a word typed as one ("sell-in") is no longer found in two ordinary words. After them:

| Run | True words learned | False words live | Is it a proof? |
|---|---|---|---|
| Proof crowd, offline, the stand-in model told the truth | 10 of 10 | 0 | No: the cause was found on this crowd, and the stand-in knows the answers |
| Proof crowd, offline, the stand-in model agrees with everybody | 10 of 10 | 4, all marked before the run as words only a model can tell | No: it shows what code alone stops |
| Development crowd, real models, `eval/results/learning_dev.json` | 10 of 11 | 0 of 12 | No: the loop was tuned on this crowd |

The proof crowd is spent. A new proof needs a new crowd, written before its run.

**Stopping it.** `learning_paused = true` stops the app's side and the schedule and deletes nothing. The deploy refuses a plan that deletes, so `learning_enabled` is not the stop button.

**Cost.** Idle: $0 a month, or $0.40 with the person key in Secrets Manager. A run: a few cents of model calls at most, plus five short function calls.

</details>
