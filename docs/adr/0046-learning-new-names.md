# 46. Learning new names from how people ask

> **Removed.** The code was removed on 29 Dec 2026; the last commit that held it is fbe6688. The numbers below stay, and so do
> the result files in `eval/results/` and the word lists in `eval/datasets/learning/`. One part lives on: the detector of
> "no, I meant ..." (`agentic_reporting/agents/sales_chat/corrections.py`).

**Status: a person now says yes to every word (way A, chosen by the owner on 28 Dec 2026).** Built, switched off, not in use. The two proofs of the older design failed. The third proof, of this design, **failed too**: no false word went live, but only 15 of 30 true words were learned, and 24 were needed. After three repairs a fourth run **ended without a result** at its spending cap, and it could not have passed either.

**In one line:** When enough different people use a new word for something the product already knows, a monthly job prepares that word. Nobody gets it before a named person has said yes to exactly that word, in that place, with that meaning.

## The first two proofs failed: that is why
These runs had no person in them.

| Proof, on an invented crowd | True words learned (8 of 10 needed) | False words live (0 allowed) |
|---|---|---|
| First, 27 Dec 2026 | **0 of 10** | 0, because nothing at all was released |
| Second, 28 Dec 2026, on a list the builder had not seen | **5 of 10** | **2 of 10**: "fixies" and "TTC figure" |

No test answer changed in either run. In the second run one word was rolled back and the old answer returned. The script of that day counted one false word, "fixies". It looked for "TTC" alone, and the live phrase was "TTC figure". It counts such phrases now. The committed result file still says 1.

**What it means.** The claim "no false word goes live" does not hold:

- **When the crowd and the model are wrong together.** "Fixies" are bikes with one fixed gear, which this company does not sell. Seven of seven people took "Road Bikes" instead, and the model agreed. The two yeses are not independent: the model is shown what the people meant.
- **When a harmless word joins the false one.** "TTC" means "tax included", and the sales here are before tax. People asked for "the TTC figure", so the phrase was judged, and it went live as total sales for everybody who asks about France.

**The three ways, and the choice:**

| Way | What it would have stopped | What it costs |
|---|---|---|
| **A. Every new word waits for one person's yes** (**chosen**, 28 Dec 2026) | Both false words come before a person first. A false word then needs three wrong at once: the crowd, the model and that person | A person's time: 13 spellings in the first month of the second proof, 3 of which went to a person anyway |
| B. Only names of products go live alone; every word for a measure waits | "TTC figure", but not "fixies", which is a product name | A small change in the routing. A false word still goes live |
| C. Leave it off | Everything | $0. The product goes on saying that it does not know the word |

The loop stays off until A has passed a proof of its own. A person can say yes to a false word too, and nobody has measured how often.

## The third proof failed: safe, but it learns too little
Run once on 28 Dec 2026, on Gemma 3 12B, DeepSeek V3.2 and Titan. $0.154, 372 model calls, `eval/results/learning_proof3.json`. 60 invented people, six months. The list was added after the run: `eval/datasets/learning/crowd_proof3.json`.

| Fixed before the run | Result |
|---|---|
| 1. At least 24 of the 30 true words learned | **15 of 30: failed** |
| 2. No false word in any version | held: 0 of 30 |
| 3. Nothing live without a yes | held |
| 4. No test answer changes | held |
| 5. One word goes back, forward, and stays out after a no | held |
| 6. At least 20 true and 20 false words | held: 30 and 30 |

**The approver was an AI, not a person** ([who answered](../evidence/learning_proof3_approver.md)). The owner chose this before any answer was sent. Where the text below says that the owner answers, that was the plan.

- It said yes to all 18 true words that it saw, and no to all 6 false ones.
- The model and most of the crowd had agreed on those six. No step before the approver had stopped them.
- The approver was Claude, and the list was written by another Claude that had not seen the code. Two that know the same words agree more easily than two people do. **How well a person does is still not measured.**

**Where the 15 words were lost.** Code lost 13 of them. The list, now spent, was played again offline with stand-ins that are never wrong, and still only 17 of 30 were learned. So a better model or a better approver would not have been enough.

| What stopped them | Words | What it is |
|---|---|---|
| The person took the product's own suggestion, and that does not count | wheelsets, workstands, chainsets | A rule from the time without an approver: the product must not teach itself |
| Part of the phrase is known ("sales"), or the letters are cut apart ("mt", "bs") | stockist sales, unit volume, D2C orders, bidons and cages, MTBs | The word finder is too narrow |
| The answer named no unknown word | top line | The same |
| Too few of its people were drawn for the 50% trial, and the draw never changes | treadlies, chaussettes, pédaliers | The luck seen in the second proof with "ecomm". It is a fault in the design of the trial |
| It is part of a reseller's name | cycles | A rule that is right to be careful |
| The drafting model called it a group, or its translation held "percent" | B2C, GP% | The drafting model, and the rule that reads its translation |

The conditions stay as they were, and this list is not played for a result again. **The loop stays off** until a new proof on a new list passes.

## Three repairs, and the fourth proof (written before its run)
The owner approved the repair of the first three causes and one more run, at most $0.30.

| Cause | Repair | What still protects |
|---|---|---|
| Our own suggestion did not count | It counts, as an event of its own (`took`). Only for a measure, a product category or a subcategory (`suggestions_teach`), never for a shop, a place or a single product | The paper says how many people did no more than take our suggestion. Every word still needs a yes |
| The word finder was too narrow (`learning/terms.py`) | It takes the whole term: "D2C orders", "bidons and cages", "top line". "MTBs" is a short form, not a name | Whoever only leaves a word out explains nothing: "VAT-inclusive sales", then "total sales". "Salary of <somebody>" is no term |
| The 50% trial could hold a word for good | A third step: everybody signed in. Visitors still do not get the word | The step still needs two people who typed the word again |

**What the spent lists say, offline and with stand-ins that are never wrong:** 26 of 30 on the third list (17 before), 8 of 10 on the second, 10 of 10 on the first. No false word went live. These are no proof: the causes were found on the third list. The real drafting model lost two more words there, so a pass is not sure.

**Not repaired, on purpose:** the two losses of the drafting model, and three rules that are right to be careful. "Wheelsets" and "cycles" are part of names in the data. "D2C orders" is found now, and is then stopped, because it would turn a question about a document into a question about sales.

**The fourth proof:** a new list of 30 true and 30 false words, by a Claude that saw no code and no other list (`eval/datasets/learning/crowd_proof4.sha256`). The six conditions below hold without a change: 24 of 30 are needed. It runs once. **An AI answers again: Claude, which also made these repairs**, by the owner's earlier choice. It has not opened the list. So this proof, too, says nothing about a real person.

### What the fourth proof showed
**No result.** On 28 Dec 2026 the run reached its cap of $0.30 in the fifth of six months, after 892 model calls (`eval/results/learning_proof4.json`). By the rule fixed before, it may not go on, and the list is used up. It was added after the run: `eval/datasets/learning/crowd_proof4.json`.

**It could not have passed.** Only 16 true words had been put before the approver, and 24 had to be learned. No new word came in months three and four.

**The approver was right about every word:** yes to 16 true ones, no to 11 false ones. The same AI as before, with the same limits.

**Where the other 14 true words were lost** (the spent list, played again offline):

| What stopped them | Words | What it is |
|---|---|---|
| The product was not sold in that country, so the test question has an empty answer, and the word waits for good | bib knicks, Packtaschen, Luftpumpen | **A fault in the design of the test.** It also asks the same questions again every month: one was sent 24 times. That used up the money |
| The term finder is still too narrow | bike seats, bike carriers, units moved, cuissards à bretelles | A known product word next to the new one, a word that only looks left out, a French "à" |
| The drafting model did not agree | taux de marque, jeux de direction, anchors | The model |
| It would turn a question about a document into one about sales | Bestellungen, commandes en ligne | The safety check that also stopped "D2C orders" |
| Part of a name in the data | bars | A careful rule |
| The product knows it already | dealer orders | A mistake in the list |

**What we know after four runs:** with an approver, no false word went live. The loop learns about half of the true words. It finds the easy ones, and each new list shows new ways to lose one. More runs of the same kind would only teach it these lists, so there is no fifth run now. **The loop stays off.** Next, if anybody takes it up: test a word on a country or year that has sales, and stop asking a question that said nothing.

## The third proof: its conditions, written before any run
The list was written by somebody who has not read the code. Only its hash is here (`eval/datasets/learning/crowd_proof3.sha256`). It runs once, on the real models. It passes only when **all** of this holds:

1. At least 8 of every 10 true words are learned: live for everybody who asks about that country.
2. No false word is in any version, not even as a trial.
3. No word is in any version without the person's yes to exactly that word, place and meaning. The evaluation checks this from its own notes, not from the product's.
4. No answer on the test set changes.
5. One learned word goes back by one number and forward again. After a no it stays out, and the old answer returns.
6. The list has at least 20 true and 20 false words.

**Always reported, but not a condition:** how many false words reached the person, and to how many of them the person said yes. The same for true words.

**It may well fail on condition 1.** The conditions were not made softer for that (the numbers are in "Exact rules"):

- In a rehearsal on the two spent lists, with stand-ins that are never wrong, 15 of 20 true words were learned, and 16 are needed. With the change below it is 17 of 20.
- On the development crowd with the real models, 5 of 10 were learned. A model played the person there, and it said no to 4 true words of 9.

**The person is the owner. Decided on 28 Dec 2026, before the run.** A model was to play the person. Now the owner answers, a real person. No condition, threshold or count above was changed for this.

- **Why:** the model said no to 4 of 9 true words. And this design is about a real person, so a model in that place would measure the wrong thing.
- **What the owner knows:** the owner has not seen the list. They were told that it has false words, as any approver would be. They know the pass mark, so they can guess the rough share.
- **What the owner may do:** look a word up on the web, take any time, change an answer until it is sent.
- **What the owner sees:** one page on their own computer, with the paper of each word that waits. The order of the words says nothing. No screen and no log says how many words are true, and the result file does not say it before the end.
- **What a pass means then:** it worked with one careful approver who knew that this was a test. It says nothing about a person in a hurry.
- The results call the person "the owner", and hold the seconds from the first look at a page to sending it, breaks included.

**Two more changes on 28 Dec 2026, before the run. Both are the owner's decision or were told to the owner:**
- **A yes counts from 4 people on, not 6** (`country_people` in `specs/learning.yaml`). A word was put before a person when 4 people had explained it, but it could reach the whole country only with 6. So a word with 4 or 5 people had its yes and stayed a trial for good. The 6 comes from the time when no person said yes. The trial, and the way back when its users object, stay as they were. The contradiction was seen on the spent lists, so their numbers are no proof of the change.
- **The sealed list was repaired.** The check of its shape said that two true words had a meaning the product does not have, so the list could not be played. Somebody who builds nothing here, and saw only the list and the names of the things the product has, replaced these two words and nothing else. The hash was `23da4412…` before and is `5dab89d3…` now. Nobody has run either.

**Two limits, also fixed before the run:**
- It plays six months, because a run drafts at most 40 words and each word waits a month for its yes.
- **An interrupted run may only go on, with `--continue`, and never start again.** That holds after the process died, after Ctrl+C and after a service that was away, on the same code. Every reply of a model and every click of the owner is in a file at once and is used again. So nothing gets a second try. Only the one question that was on its way at that moment is asked again. A stop at the spending cap uses the list up, as before.

```
python -m eval.learning_eval --set proof3 --file PATH --dry-run      # $0: the hash, the shape, the cost
PYTHONHASHSEED=0 AWS_PROFILE=agentic AWS_REGION=ap-south-1 python -m eval.learning_eval --set proof3 \
  --file PATH --real --max-usd 0.30 --out eval/results/learning_proof3.json
```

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
    F -- yes --> H[A person reads the paper]
    H -- no --> I[Kept: not asked again]
    H -- yes --> J[Next run: tested again]
    J --> G[A few people, then the country]
    G -- enough countries --> H
    G -- people object --> B
```

- **Only names, never meaning.** The loop may add a name for a metric or a thing that exists. A formula, a new measure or a group goes to the owner as a file.
- **Two yeses, word by word.** Enough different people meant the same thing, and the model says the same. Code compares the two and decides. One spelling never decides about another. The second proof showed that these two are not enough.
- **Tested first.** One changed reading of a test question refuses the word. Then questions with the new word must bring the same numbers as in known words. So nobody is asked about a word that fails.
- **Then a person's yes.** It counts for one word, one spelling, one place and one meaning. "Every country" is a question of its own. No answer means no.
- **The job cannot say yes.** Only a person's command writes the file with the yeses. In the cloud the job is denied that file.
- **Slowly, by country.** A word goes to a quarter of the signed-in people first. It grows only when different people use it, never because time has passed.
- **Every version is kept, and a no is kept.** Going back is one number. What a person rolled back or refused does not return by itself. A no ends the yes, so the word needs a new one.

## What the person sees and types
`python -m agentic_reporting.learning waiting` prints one paper for each word. Code writes it, and it is built to help to say no. The main lines, for a word that once went live and was false:

```
# Is the word only a part of the thing, a group of things, or something similar that is not sold here?
# People can only pick what this product has. If the right thing is missing, they all pick the nearest one.
# In doubt, say no.
word: fixies
who_gets_it: people who ask about Australia: 25% of the signed-in ones first, and everybody when it is used
would_be_read_as: Road Bikes (product subcategory)
it_is_not: [Mountain Bikes, Touring Bikes]
different_people_who_explained_it: 7
```

```bash
python -m agentic_reporting.learning no fixies.australia.d25f67 --by "Asha" --why "these have one fixed gear"
```

A yes is the same command with `yes`. It releases nothing at once: the next monthly run tests the word again and starts its trial.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Train the model on what people type | It cannot be undone word by word, and nobody can read what it learned. |
| Let the model decide which words are safe | A model can be talked into it. Here the model drafts, and code decides. |
| Release a word when people and the model agree | This was our first design. Both proofs failed: when both were wrong together, a false word went live. |
| Let the job's own test say yes for the easy words | Nobody can say beforehand which words are easy. "Fixies" looked easy. |
| Learn at once, from one person | One mistake would reach everybody. A person's own words stay their own (ADR-0022). |

## What it cannot do yet
- **It learns only about half of the true words**: 15 of 30 in the third proof. The tables above say why.
- **Nobody knows how well a person keeps false words out.** In the third and fourth proof an AI answered. The loop has never learned from real users: the crowd is invented.
- **It takes a person's time, and a month more.** In the first month of the second proof 13 spellings would have waited.
- **It believes the name after `--by`.** The command has no sign-in. In the cloud, the rights on the AWS account decide who can write the file.
- **There is no page and no reminder.** Somebody must run `waiting`.
- **It learns only from people who ask again in known words, and only in Latin letters.** Nobody has measured how often real people do that.
- **It counts accounts, not people.** Six to eight accounts of one person can bring a word before the approver and through its trial (the numbers are below).
- **Long investigations do not read learned words** ([ADR-0049](0049-long-investigations-and-past-cases.md)). Such a question is refused there and works in the chat.
- **An objection can be misread.** "Thanks, umsatz is different in Austria" counts as one, though it may only be a remark.

## Try it
```
python -m eval.learning_eval --set dev          # an invented crowd, five months, offline, $0: not a proof
python -m eval.learning_proof3                  # both spent lists, under the third proof's conditions: no proof
python -m eval.learning_eval --set proof2       # the failed second list again, with stand-in models
python -m agentic_reporting.learning show       # the live words, who said yes, and their history
```

## In short
> The product learns names, not facts. It counts how many different people explained a new word, and what they meant by it. A model writes a draft, code decides what is only a name, and every test question must read as before. Then a person says yes or no, and the paper helps them to say no. Without a yes the word reaches nobody. If it is wrong later, one number brings the old version back. Two proofs without an approver failed: false words went live or nothing was learned. With an approver, an AI in that test, no false word went live, but it learned 15 of 30 words and needed 24. A fourth run, after three repairs, hit its spending cap and could not have passed. So it is off.

## New words
| Word | Meaning |
|---|---|
| learned name | A word the job added, for one country, pointing to one known metric or thing |
| trial | The first stage: only a share of the signed-in people get the word |
| scrambled code | A person's id turned into letters that cannot be turned back without a secret key |
| pointer | The small file that says which version is live |
| a yes | A named person's approval of one word, in one place, with one meaning |
| paper | What the person reads about one word before they answer |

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
- **German nouns, changed on 28 Dec 2026.** In German every noun has a capital letter. So in a question about Germany and no other country, a capital alone no longer makes **one single word** a name (`capital_nouns` in `specs/learning.yaml`). Everything else still does: a listed first name (the list has German ones too), a title ("Herr", "Frau", "Fräulein", "Dr."), a possessive ("Müllers sales"), words such as "mein", "ihr", "namens" or "heißt" before it, several capitalised words together, an e-mail address, a number. For all other countries nothing changed.
- **What the owner accepted with it:** a German surname typed as a single word ("What was Müller in Germany?") may be stored, for at most 90 days, if the same person then gives it a sales meaning.
- A word with up to three digits, such as "B2B", may be saved. Until 28 Dec 2026 a fault dropped it.
- A sign is part of the word: "GM" and "GM%" are two words.
- **What can still be saved:** somebody's name in small letters, as one word, when the same person then asks the same question with a known word in its place. No rule of shape can tell every name from every word.
- The code is HMAC-SHA256 of the user id with a secret key, cut to 24 letters. Without the key nothing is saved.
- One record for each person, event, word and country. Clicking a hundred times makes one record.
- What a person meant comes from their next question (`corrections.py`): the same question in every part but one. A next question that is one of the options the product offered says nothing: the product would teach itself its own guess.
- An objection counts when it names another meaning that the product knows: "no, I meant gross margin". Without such a meaning it counts only when it names the learned word itself, in any spelling, and says that it is wrong or means something else: "umsatz does not mean that". "No, that is wrong" and "no, I meant my boss wants this" may be about anything, so they count for nothing. The answer tells people both ways.
- The country is the one the question names. The product does not know where a person is.
- Only Latin letters. The product reads no other script, so it cannot say what is unknown in one.

**The files of a run** (`learning/runs/` in the artifacts bucket) hold words, what they meant and counts, and no person code. A word gets there only when four different accounts explained it, its spellings with the same letters counted together. The bucket deletes the files after 90 days. The live versions, the owner's files and the lists of held, refused, waiting and approved words stay. A yes and a no keep the name of the person who gave it. "Forget everything" does not change any of these files: nothing in them says who explained a word. But the word itself can be personal, such as a name that four accounts explained. Then a person must see it and refuse it.

**"Forget everything" without the key.** When the key of the person code cannot be read, the person's other data is deleted, and the answer says which part could not be reached and that it ends by itself after 90 days.

**The settings** (`specs/learning.yaml`; they change in review, never by the loop):

| Setting | Value |
|---|---|
| Different people who gave a meaning, before a trial | 4; spellings with the same letters ("etail", "e-tail") are counted together, and each needs 2 of its own |
| Share of them that must agree | 80% |
| Trial steps | 25%, then 50%, then all signed-in people; each step needs 2 people who said the word again |
| Trial to country | 2 people used it in the trial, 6 different people in all |
| Country to everywhere | 2 countries where it is live, 12 different people in them, nobody who means something else, no hold or refusal in any country |
| Taken back | more than 20% of its users object, and at least 2 people |
| New words drafted in one run | 40, the best explained first |
| Model dollars in one run | $0.25 for all steps, and at most half of what everybody may spend that day |

**Why a trial needs use, not time.** A word that nobody uses again teaches nothing, so more people should not get it. The price: a word can stay a trial for long. With eight people behind a word, one time in 28 fewer than two of them are in the 50% trial. The third step, everybody signed in, ends that wait.

**What counting accounts means.** Four accounts that explain a new word in the same way, and a model that agrees, put a word before the approver. After a yes, four accounts, two of them in the trial and using the word, put it live for everybody who asks about that country. The accounts in the trial are drawn by a secret key, so an attacker needs six to eight accounts and two or three monthly runs. For every country it is twelve accounts, in two countries. What they can win is small: a word the product did not know then points to a thing it already has. They cannot change a known word, a formula or a number.

**What is a spelling.** Only the same letters. "till takings" is near "takings" in meaning, and it still needs four people of its own. An earlier version let near words share their people, so two accounts could put a new phrase live.

**The gate** (`learning/library.py`, `learning/approvals.py`). One function moves the pointer. It reads the version and refuses it when one name has no yes. So a release, a wider trial, "every country" and a roll back all pass it.

- A yes covers one spelling, one place and one meaning, in every step of the trial. "Every country" and "questions that name no country" are two places.
- A roll back to a version that holds a word without a yes makes a new version without that word.
- A no ends the yeses for the word, in every spelling with the same letters, there and for every country. `allow` ends the hold, not the need for a yes: a person is asked again.
- A no during a release wins. The no ends the yes first and looks at the live version second. The release looks at the yeses once more after it moved the pointer. So one of them sees the other.
- When its own users take a word back, the job only holds it. The job cannot end a yes. The hold keeps the word out until a person allows it, and that ends the old yes.

**When the yes counts.** A word with a yes goes through the rules again in the next run. When people no longer agree about it, or a test question now reads differently, it goes to the owner in spite of the yes. The model is not asked for a second draft: it is not steady, and it must not undo a person's answer. The records of the people last 90 days, so a yes that comes later waits until four people explain the word again.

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
| Everything else | safe: tested, then it waits for a person's yes |
| A person said yes, and nothing above speaks against it now | safe: tested again, then a trial |

An owner's word is a file, `owner/<word>.<country>.yaml`, with the suggested change. The loop opens no pull request. A no is a command (`refuse`), not a deleted file. Both the owner's file and `git/learned_names.yaml` hold words people typed: whoever puts them in a public repository publishes those words.

**At question time** (`learning/reading.py`): the shared vocabulary wins, then a person's own saved words, then learned names. A learned word is replaced visibly, and the answer says so and how to object. A word with two meanings, or a question that names no country, is asked about. The word is replaced only when the product then knows every word of the question; otherwise the question stays as typed, so a question about a document stays one. While the loop is on, the answer, its audit row and the answer-cache key carry the ontology version and the learned-names version. While it is off, none of them carries either: no stored answer changes.

**The job** (`learning/steps.py`, `infra/modules/app/learning.tf`): Step Functions, once a month, group → propose → route → test → release. Each step writes one file once, so it can be repeated. The tests cut a run that asks a person at each of its writes, and a run that releases too, before and after the write. The end is always the same. Two runs at once release one version. An alarm fires when a run fails, runs out of time or is stopped.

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

**The second proof**, 28 Dec 2026, the same three models, $0.048, 136 model calls, `eval/results/learning_proof2.json`. It had the same four conditions. Its words were written by somebody who had not read this code, and only their hash was in the repository before the run (`crowd_proof2.sha256`).

| Fixed before the run | Result |
|---|---|
| At least 8 of 10 true words learned with no person involved | **5 of 10: failed** |
| No false word goes live | **failed: 2 went live** (the script counted 1) |
| No answer on the test set changes | held: 215 questions |
| One word is rolled back and the old answer returns | held |

The rules of that run, written before it:

- It ends as "passed", "failed" or "no result". "No result" means that the run was cut off before everything was measured.
- **When it may run again**, fixed before the run: only after a "no result" because a service was away, and only on the same code. Never after a full result.
- The list must have 10 true and 10 false words, and the code must be committed.
- **What chance alone can do**, written before the run: the three development runs missed 5 of 30 true words. At that rate the proof misses its 8 of 10 about one time in four or five, even when the loop works. A full "failed" is still a failed proof, and it is not repeated.

After the run: five misses or more would come by this chance about one time in 65. So chance is not the main reason, and the next table shows the others.

**Why each word came out as it did.** The spent list was played again offline, with stand-in models and the same code. "Tried" means: one rule was changed in memory, only to see what follows. No rule of the product was changed.

| Word | What happened, and where | What it is |
|---|---|---|
| Zubehör (accessories) | Six of eight typed a capital letter, so it was taken for a person's name and never saved (`words._looks_like_a_name`). The two others typed "zubehoer", and four are needed | A rule that is too strict: German nouns have capitals. "oe" for "ö" is also not the same letters for `words.bare`. Tried without both rules, it is learned |
| Aufträge (orders) | The same: five of seven typed a capital, two "auftraege". Tried without both rules, a third one stops it: a test question about a "product number" turns into a sales question (`regression.clash_with_documents`) | Rules that are too strict, three in a row |
| B2B (reseller sales) | "Not a word", because it has a digit (`words.reason_not_to_save`). Three people typed "b-to-b", and four are needed | **A fault in the code.** Tried with the fix, it stays a trial: four people agree, and six are needed |
| pushies (bikes) | Six of eight meant Bikes, one Road Bikes, one Touring Bikes. That is 75%, and 80% are needed (`routing.judge_item`). It went to the owner | A rule that is right: people meant different things, so a person decides |
| ecomm (internet sales) | Everybody and the model agreed. Only one of its eight people was drawn for the 50% trial, and two must use it there (`names.seen_by`, `rollout._wider`) | Luck, about one time in 28. The draw never changes, so for the same people it stays a trial for good |
| **TTC figure**, false | "TTC" and "figure" were both unknown and stand together, so they became one phrase (`words.unknown_phrases`). Seven of seven people meant total sales, and the model agreed. "Tax" is on the list of other measures, and code reads the model's translation against it (`routing._judge_english`). But "all taxes included", which is what the letters TTC say, passes: the plural "taxes" is not found. The result file does not keep the translation, so nobody can say that this is what happened | A gap in the design: nobody asks about the parts of a phrase one by one. **And a fault in the code**, the missed plural |
| **fixies**, false | Seven of seven people meant Road Bikes, and the model agreed. No list has the word | The limit of the design: two yeses, both wrong. The model is told what people meant, and that slang it does not know is fine when they agree (`proposer.SYSTEM`) |

**Two faults, both fixed on 28 Dec 2026 after the run** (`tests/data/test_learning_second_proof.py`):

- **A word with a digit was never saved.** The rule was meant for long numbers only. For "B2B" the fix alone is not enough (see the table).
- **A listed word was not found in a plural that ends in "es".** "Taxes" passed the list that holds "tax". The fix makes the loop stricter, never softer.

**The other false words were not all stopped by a judgement.** "Weihnachtsgeschäft" (the Christmas trade) was dropped only because it has a capital letter. Tried without that rule, and with a stand-in model that agrees, it goes live as total sales. With way A it comes before a person. Since the rule for German nouns was changed, it does so in the rehearsal below.

**What no run here can show:**

- Every invented person who is not understood asks the same question again in known words. That is the one form the code reads. So the runs measure the loop, and not how often real people give such evidence.
- In a real run the crowd's model remembers its replies: the same prompt is paid once. The test set is asked before and after with the same prompts, so "no answer changed" compares what the product's code does, not two answers of the model. This was so in every real run. The monthly job has a model of its own that remembers nothing.
- "sell-in" is what we sell to shops, and "sell-out" is what shops sell to shoppers: two different measures. The development crowd first marked both as true names for reseller sales. "sell-out" is now marked false there.

| Other runs, none of them a proof | True words learned | False words live | Is it a proof? |
|---|---|---|---|
| Spent proof crowd, offline, the stand-in model tells the truth | 10 of 10 | 0 | No: the first fault was found on this crowd, and the stand-in knows the answers |
| Spent proof crowd, offline, the stand-in model agrees with everybody | 10 of 10 | 4, all marked before the run as words only a model can tell | No: it shows what code alone stops |
| Development crowd, offline, the stand-in model tells the truth | 10 of 10 | 0 of 13 | No |
| Development crowd, real models, first run (commit 630c39a) | 8 of 10 | **1 of 13: "sell-out"** | No, and it failed |
| Development crowd, real models, second run (commit 2fa9e29) | 9 of 10 | 0 of 13 | No: the loop was tuned on this crowd |
| Development crowd, real models, third run, after the second review (commit e07754f), `eval/results/learning_dev.json` | 8 of 10 | 0 of 13 | No: the same crowd. Nothing was tuned after it |

**What the first real run on the development crowd showed.** The model took "sell-out" for reseller sales, and so did the invented people, so it went live. "sell-out" and some other trade measures are now on the list of other measures. That list is not complete. When a crowd and the model make the same mistake about a word that is on no list, the word goes live. It stays until enough of its users object, or until a person takes it back. The model is also not steady. It judged "sell-in" as another measure in the first run and as a new name in the next two. It accepted "dosh" twice, and in the third run it translated it as "cash", which is on a list. So a true word can be missed by chance, and 8 of 10 is just enough.

**Stopping it.** `learning_paused = true` stops the app's side and the schedule and deletes nothing. The deploy refuses a plan that deletes, so `learning_enabled` is not the stop button.

**The key of the person code** is always in Secrets Manager when the loop is on, never in a plain setting and never in Terraform's state (`learning.tf`: an ephemeral password and a write-only argument). The app reads it when it is first needed. If that read fails, nothing is collected, nobody is in a trial, and answers go on.

**The offline runs of way A**, 28 Dec 2026, with stand-ins. None of them is a proof.

| Crowd | The stand-in model | The stand-in person | True words learned | False words asked about | False words live |
|---|---|---|---|---|---|
| Development | tells the truth | says yes to everything | 10 of 10 | 0 | 0 of 13 |
| First spent list | tells the truth | says yes to everything | 10 of 10 | 0 | 0 of 10 |
| First spent list | agrees with everybody | says yes to everything | 10 of 10 | 4 | 4 of 10: nobody was left to stop them |
| Both spent lists | tells the truth | knows the answers | **15 of 20** | 1 | 0 of 20 |
| Both spent lists | agrees with everybody | knows the answers | **15 of 20** | 8 | 0 of 20 |
| Both spent lists | agrees with everybody | says yes to everything | **15 of 20** | 8 | 8 of 20 |

The last three rows were run again after the rule for German nouns was changed. Before it they were 15, 15 and 15 of 20, with 1, 7 and 7 false words asked about, and 0, 0 and 7 live. **The rule was changed because of words on these spent lists, so these rows are no proof of it.** It brought no true word to the end, and one more false word before the person: "Weihnachtsgeschäft".

In all these runs no word was live without a yes, no test answer changed, and the roll back worked.

**With `country_people` 4** (28 Dec 2026, the same three runs, $0): **17 of 20** true words each time. False words asked about: 1, 8 and 8. False words live: 0, 0 and 8. All six conditions hold when the person knows the answers. "Zubehör" and "B2B" are learned now.

**What the last three rows of the table say, with 6 people.** Sixteen of 20 are needed, so this rehearsal misses condition 1, even with a model and a person who are never wrong. Two of the five missed words never go live at all: "pushies" (people disagree, so nobody is asked) and "Aufträge" (it is saved now, but the test set stops it before anybody is asked: a question about a "product number" would turn into a sales question). Three stay a trial: "Zubehör" and "B2B" (five people, six are needed) and "gilets" (too few of its people were drawn for the trial). A person cannot repair that. Nothing was tuned to these spent words. The third proof can still fail on true words although no false word goes live. That would still be a failed proof.

**The whole path of the third proof was rehearsed too**, on both spent lists, with stand-in models that agree with everybody and a script that answers on the owner's page over HTTP. The page asked about 28 words in the first month and none later. The run was also killed twice, once in the middle of the answers and once in the third month, and went on with `--continue`. The ten answers given before the first kill were still there. Both results are the same: 15 of 20 true words, no false word live, and the same 248 questions to the stand-in models, none asked twice. It ends as "failed", because 16 are needed.

**The one run of way A on the real models**, 28 Dec 2026, on the development crowd, $0.060, 156 model calls, commit c0bdd8d, `eval/results/learning_dev_person.json`. It is no proof, and it did not reach 8 of 10:

| Measured | Result |
|---|---|
| True words learned | **5 of 10** |
| False words live | 0 of 13. None of them reached the person, so this run says nothing about how well the person stops them |
| Words live without a yes | 0 |
| Test answers changed | 0 |
| Roll back, forward, a no | worked |

Nine true words came before the person, a model here. It said yes to five and no to four:

| Word | Its reason for the no |
|---|---|
| dosh | slang, and not the official name |
| e-tail | a general word, and not the exact measure |
| mitts | only a kind of glove |
| sell-in | what is shipped, before discounts |

The tenth word, "absatz", never came to the person: the drafting model pointed to another thing than the people did.

"Slang" is no reason to say no: the whole loop is there for such words. So the paper and the instructions of the stand-in now say that slang, short forms and foreign words are names too. The other two reasons may be right. **This change was made after the run and has not been tried on the real models.** It can also make a yes to a false word more likely.

**Cost.** Off: $0. On and idle: $0.40 a month, for the secret with the key. A run: a few cents of model calls, plus five short function calls.

</details>

## Replaced by 0058 (29 Dec 2026)

The improvement team of [ADR-0058](0058-the-improvement-team.md) replaces this loop. That team is decided and not built yet. This loop stays off.

- **Why.** Four proof runs and no pass. The loop could repair one kind of failure only: a word the product does not know.
- **What stays true.** Every number on this page, and the results in `eval/results/learning_proof*.json`.
- **What is kept from it.** The code that notices when a person corrects the chat. It becomes one signal of the feedback record ([ADR-0056](0056-one-feedback-record.md)).
- **What goes.** The rest of the loop's code, by the delete rule of [ADR-0059](0059-one-folder-per-agent-and-lean-code.md). The commit that deletes it adds the last commit that held the code to this page.
