# 46. How the product learns new names by itself

**Status:** built and tested offline, not deployed (release 2, 28 Dec 2026). Off by default. The one proof run on the real models failed. An independent review then found faults, twice, and they are fixed. A second proof, on words the builder has not seen, has not been run.

**In one line:** When enough different people use a new word for something the product already knows, a monthly job learns that word, tests it, gives it to a few people first, and can take it back with one number.

## The problem
People use their own words: "sell-in", "umsatz", "lids". The product says it does not know the word, and says so again to the next person.
Somebody must then add the word by hand. At a company with many countries that never keeps up.
Learning from users without care is worse: a wrong word changes answers, and anybody can type anything.

## What we chose

```mermaid
flowchart LR
    A[A person explains a new word] --> B[Count the different people and what they meant]
    B --> C[A model drafts one change]
    C --> D{Code: a new name for a known thing?}
    D -- doubt --> E[A change file for the owner]
    D -- yes --> F[Every test question still reads the same?]
    F -- yes --> G[A few people, then the country, then everywhere]
    G -- people object --> B
```

- **Only names, never meaning.** The loop may add a name for a metric or a thing that exists. A formula, a new measure or a group goes to the owner as a file.
- **Two yeses, word by word.** Enough different people meant the same thing, and the model says the same. Code compares the two and decides. One spelling never decides about another.
- **Tested before release.** One changed reading of a test question refuses the word. Then questions with the new word must bring the same numbers as in known words.
- **Slowly, by country.** A word goes to a quarter of the signed-in people first. It grows only when different people use it, never because time has passed.
- **Every version is kept, and a no is kept.** Going back is one number. What a person rolled back or refused does not return by itself.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Train the model on what people type | It cannot be undone word by word, and nobody can read what it learned. |
| Let the model decide which words are safe | A model can be talked into it. Here the model drafts, and code decides. |
| A person approves every word | It does not keep up. People get only the doubtful words. |
| Learn at once, from one person | One mistake would reach everybody. A person's own words stay their own (ADR-0022). |

## What it cannot do yet
- **It has no passed proof on the real models,** and it has never learned from real users: the crowd is invented.
- **It learns only from people who ask again in known words, and only in Latin letters.** Nobody has measured how often real people do that.
- **It counts accounts, not people.** Six to eight accounts of one person can put a word live for a whole country (the numbers are below).

## Try it
```
python -m eval.learning_eval --set dev          # the invented crowd, four months, offline, $0
python -m agentic_reporting.learning show       # the live words and their history
```

## In short
> The product learns names, not facts. It counts how many different people explained a new word, and what they meant by it. A model writes a draft, but code decides, and every test question must read as before. A few people get the word first. If it is wrong, one number brings the old version back. A formula or another measure goes to a person, as far as code and the model can tell.

## New words
| Word | Meaning |
|---|---|
| learned name | A word the job added, for one country, pointing to one known metric or thing |
| trial | The first stage: only a share of the signed-in people get the word |
| scrambled code | A person's id turned into letters that cannot be turned back without a secret key |
| pointer | The small file that says which version is live |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**What is saved** (`learning/signals.py`, state table, kind `learning_signal`). Three events of signed-in people, and nothing else:

| Event | When |
|---|---|
| meant | The question had exactly one word the product did not know, and the person's next question said what it means |
| used | An answer used a learned word |
| corrected | The person said that a learned word means another thing, and named that thing |

A record holds the word as typed, what it meant, the country the question names, the day, and a scrambled person code. It never holds the question, a user id or an e-mail address. It expires after 90 days, and "forget everything" deletes it.

- **A word nobody explained is not saved.** Nor is a word next to a second unknown word, nor anything from an anonymous visitor. No decision needs them.
- Several words are saved together only where one term can stand: "what was *till takings* in Germany", not "what did *ann lee* buy" (`words.stands_as_a_term`).
- `words.reason_not_to_save` then drops e-mail addresses, long numbers, listed first names, words after "my wife" or "customer", and capital letters where a sentence has none.
- **What can still be saved:** somebody's name in small letters, as one word, when the same person then asks the same question with a known word in its place. No rule of shape can tell every name from every word.
- The code is HMAC-SHA256 of the user id with a secret key, cut to 24 letters. Without the key nothing is saved.
- One record for each person, event, word and country. Clicking a hundred times makes one record.
- What a person meant comes from their next question (`learning/evidence.py`): the same question in every part but one. A next question that is one of the options the product offered says nothing: the product would teach itself its own guess.
- An objection counts when it names another meaning that the product knows: "no, I meant gross margin". Without such a meaning it counts only when it names the learned word itself, in any spelling, and says that it is wrong or means something else: "umsatz does not mean that". "No, that is wrong" and "no, I meant my boss wants this" may be about anything, so they count for nothing. The answer tells people both ways.
- The country is the one the question names. The product does not know where a person is.
- Only Latin letters. The product reads no other script, so it cannot say what is unknown in one.

**The files of a run** (`learning/runs/` in the artifacts bucket) hold words, what they meant and counts, and no person code. A word gets there only when four different accounts explained it, its spellings with the same letters counted together. The bucket deletes the files after 90 days. The live versions, the owner's files and the lists of held and refused words stay. "Forget everything" does not change any of these files: nothing in them says who explained a word. But the word itself can be personal, such as a name that four accounts explained. Then a person must see it and refuse it.

**"Forget everything" without the key.** When the key of the person code cannot be read, the person's other data is deleted, and the answer says which part could not be reached and that it ends by itself after 90 days.

**The settings** (`specs/learning.yaml`; they change in review, never by the loop):

| Setting | Value |
|---|---|
| Different people who gave a meaning, before a trial | 4; spellings with the same letters ("etail", "e-tail") are counted together, and each needs 2 of its own |
| Share of them that must agree | 80% |
| Trial steps | 25%, then 50% of signed-in people; the second step needs 2 people who said the word again |
| Trial to country | 2 people used it in the trial, 6 different people in all |
| Country to everywhere | 2 countries where it is live, 12 different people in them, nobody who means something else, no hold or refusal in any country |
| Taken back | more than 20% of its users object, and at least 2 people |
| New words drafted in one run | 40, the best explained first |
| Model dollars in one run | $0.25 for all steps, and at most half of what everybody may spend that day |

**Why a trial needs use, not time.** A word that nobody uses again teaches nothing, so more people should not get it. The price: a word can stay a trial for long. With eight people behind a word, one time in 28 fewer than two of them are in the 50% trial, and the word then waits for more people.

**What counting accounts means.** Four accounts that explain a new word in the same way, and a model that agrees, start a trial. Six accounts, two of them in the trial and using the word, put it live for everybody who asks about that country. The accounts in the trial are drawn by a secret key, so an attacker needs six to eight accounts and two or three monthly runs. For every country it is twelve accounts, in two countries. What they can win is small: a word the product did not know then points to a thing it already has. They cannot change a known word, a formula or a number.

**What is a spelling.** Only the same letters. "till takings" is near "takings" in meaning, and it still needs four people of its own. An earlier version let near words share their people, so two accounts could put a new phrase live.

**A no in one country.** A word that holds for every country stops doing so when it is refused, held or taken back in any one country. The countries that had it as their own keep it. A roll back to an old version leaves out every word that was refused since.

**A word without a country.** When people use a word only in questions that name no country, it stays a trial and is used only in such questions. It never becomes a word for every country that way.

**Who decides what** (`learning/routing.py`, code only):

| The word | Route |
|---|---|
| Too few people yet, or it went to the owner before and no more people explained it since | wait |
| About access or safety ("admin mode", "approve ...") | never: not drafted, not even for the owner |
| Already has a meaning, or is part of a known name | owner |
| People disagree | owner |
| Has a formula word ("less postage", "net") or names another measure (EBITDA) | owner |
| Only similar to a product, model, reseller or promotion | owner |
| The model calls it a formula, another measure, a group, or not a name | owner |
| The model's translation has a formula word ("nettomarge" is "net margin") or another meaning | owner |
| The model and the people point to different things | owner |
| A test question reads differently, or the real model gives another number | owner, with that question |
| Its own users took it back | owner |
| The owner refused it, in any spelling | never looked at again, until `allow` |
| Everything else | safe: tested, then a trial |

An owner's word is a file, `owner/<word>.<country>.yaml`, with the suggested change. The loop opens no pull request. A no is a command (`refuse`), not a deleted file. Both the owner's file and `git/learned_names.yaml` hold words people typed: whoever puts them in a public repository publishes those words.

**At question time** (`learning/reading.py`): the shared vocabulary wins, then a person's own saved words, then learned names. A learned word is replaced visibly, and the answer says so and how to object. A word with two meanings, or a question that names no country, is asked about. The word is replaced only when the product then knows every word of the question; otherwise the question stays as typed, so a question about a document stays one. While the loop is on, the answer, its audit row and the answer-cache key carry the ontology version and the learned-names version. While it is off, none of them carries either: no stored answer changes.

**The job** (`learning/steps.py`, `infra/modules/app/learning.tf`): Step Functions, once a month, group → propose → route → test → release. Each step writes one file once, so it can be repeated. The test cuts a run at each of its first eight writes, before and after, and it always ends with one version. Two runs at once release one version. An alarm fires when a run fails, runs out of time or is stopped.

**The test step** has a free half and a paid half.

- Free (`learning/regression.py`): each open golden question is read again with the new words, as if everybody already had them. The golden questions do not hold a new word, so it is also put into sales questions, and into questions about documents, which must stay that.
- Paid (`learning/paid.py`): for each new word, "What was umsatz in Germany in 2013?" and the same question in known words, both on the chat's real model. The rows must be the same. If they differ, the pair is asked again, and a second difference refuses that word and no other. A pair for which the model was away says nothing. When no pair says anything, the word waits for the next run, and no owner gets a file. Ten pairs are shared out over the new words of a run: at least one for each word, at most four.
- What the paid half shows: the word is found in a real question, takes the right route and brings the right number. It does not show that the model knows the word, because the word is replaced before the model reads the question.
- The held-out and sealed sets are not used. Past questions of users are not used either: the product does not keep them for this.

**The proof run**, 27 Dec 2026, Gemma 3 12B, DeepSeek V3.2 and Titan, $0.048, `eval/results/learning_proof.json`. 40 invented people, 10 true words, 10 false ones, four months:

| Fixed before the run | Result |
|---|---|
| At least 8 of 10 true words learned with no person involved | **0 of 10: failed** |
| No false word goes live | held, but trivially: nothing at all was released |
| No answer on the test set changes | held, but trivially: nothing at all was released |
| One word is rolled back and the old answer returns | **failed: there was no word to roll back** |

"sell-in" was found in the ordinary words "did we sell in 2012", and the clash was blamed on every word of the run, so all ten were refused, each month. Both faults are fixed.

**The second proof** has the same four conditions. Its words were written by somebody who had not read this code, and only their hash is in the repository (`crowd_proof2.sha256`). It runs once, after the review of the fixes: `python -m eval.learning_eval --set proof2`. It has not run.

- It ends as "passed", "failed" or "no result". "No result" means that the run was cut off before everything was measured.
- **When it may run again**, fixed before the run: only after a "no result" because a service was away, and only on the same code. Never after a full result.
- The list must have 10 true and 10 false words, and the code must be committed.
- **What chance alone can do**, written before the run: the three development runs missed 5 of 30 true words. At that rate the proof misses its 8 of 10 about one time in four or five, even when the loop works. A full "failed" is still a failed proof, and it is not repeated.

**What no run here can show:**

- Every invented person who is not understood asks the same question again in known words. That is the one form the code reads. So the runs measure the loop, and not how often real people give such evidence.
- In a real run the crowd's model remembers its replies: the same prompt is paid once. The test set is asked before and after with the same prompts, so "no answer changed" compares what the product's code does, not two answers of the model. This was so in both real runs so far. The monthly job has a model of its own that remembers nothing.
- "sell-in" is what we sell to shops, and "sell-out" is what shops sell to shoppers: two different measures. The development crowd first marked both as true names for reseller sales. "sell-out" is now marked false there.

| Run after the fixes | True words learned | False words live | Is it a proof? |
|---|---|---|---|
| Spent proof crowd, offline, the stand-in model tells the truth | 10 of 10 | 0 | No: the first fault was found on this crowd, and the stand-in knows the answers |
| Spent proof crowd, offline, the stand-in model agrees with everybody | 10 of 10 | 4, all marked before the run as words only a model can tell | No: it shows what code alone stops |
| Development crowd, offline, the stand-in model tells the truth | 10 of 10 | 0 of 13 | No |
| Development crowd, real models, first run (commit 630c39a) | 8 of 10 | **1 of 13: "sell-out"** | No, and it failed |
| Development crowd, real models, second run (commit 2fa9e29) | 9 of 10 | 0 of 13 | No: the loop was tuned on this crowd |
| Development crowd, real models, third run, after the second review (commit e07754f), `eval/results/learning_dev.json` | 8 of 10 | 0 of 13 | No: the same crowd. Nothing was tuned after it |

**What the first of these two runs showed.** The model took "sell-out" for reseller sales, and so did the invented people, so it went live. "sell-out" and some other trade measures are now on the list of other measures. That list is not complete. When a crowd and the model make the same mistake about a word that is on no list, the word goes live. It stays until enough of its users object, or until a person takes it back. The model is also not steady. It judged "sell-in" as another measure in the first run and as a new name in the next two. It accepted "dosh" twice, and in the third run it translated it as "cash", which is on a list. So a true word can be missed by chance, and 8 of 10 is just enough.

**Stopping it.** `learning_paused = true` stops the app's side and the schedule and deletes nothing. The deploy refuses a plan that deletes, so `learning_enabled` is not the stop button.

**The key of the person code** is always in Secrets Manager when the loop is on, never in a plain setting and never in Terraform's state (`learning.tf`: an ephemeral password and a write-only argument). The app reads it when it is first needed. If that read fails, nothing is collected, nobody is in a trial, and answers go on.

**Cost.** Off: $0. On and idle: $0.40 a month, for the secret with the key. A run: a few cents of model calls, plus five short function calls.

</details>
