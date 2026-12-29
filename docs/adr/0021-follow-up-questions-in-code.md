# 21. How does the chatbot understand "and France?"

**In one line:** Code rewrites a follow-up into one full question, shows it, and asks that.

## The problem
People talk in short follow-ups: "What were sales in Canada last month?", then "and France?".
"and France?" alone means nothing. If the bot guesses what it means and gets it wrong, the
user gets a wrong number and does not know it. If it remembers the chat in some hidden way,
two people asking the same words could get different answers.

## What we chose

```mermaid
flowchart LR
    A["Message: and France?"] --> B[Last turn of this thread]
    B --> C[Rewrite by code: swap Canada for France]
    C --> D{Read it back: exactly the change we meant?}
    D -- yes --> E["Ask: What were sales in France last month?"]
    D -- no --> F[Ask the user for the full question]
```

- Only the last turn of the same thread is used, and only if it was answered.
- Code, not a model, turns the follow-up into one full question.
- The full question is shown to the user ("Read as: ...") and written to the audit log.
- The rewrite is read back by the same code. If anything else changed, it is dropped.
- When the bot cannot carry a follow-up over safely, it asks. It never guesses.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| A model rewrites the question | Its rewrite would need its own checking, and it costs a call |
| Send the whole chat to the pipeline | Answers would depend on hidden history; the audit would not show what was asked |
| Carry filters into every new question | A full question would silently get an old filter |

## What it cannot do yet
- It looks at the last turn only, and only English cue words ("and", "what about").
- "and last quarter?" after a comparison ("this quarter vs last year") is not guessed: it asks.
- No real model has been run on these conversations yet; the eval uses a fake.

## Try it
```
python -m eval.chat_threads_eval
pytest -q tests/agents/sales_chat/test_followup.py tests/agents/sales_chat/test_session.py
```

## In short
> "A follow-up is rewritten by code into one standalone question, which we show to the user
> and log. The rewrite is parsed again, and if it holds anything other than the change we
> meant, we ask instead. So the shared pipeline never sees a conversation, and the same
> question always gives everyone the same answer."

## New words
| Word | Meaning |
|---|---|
| follow-up | A short message that leans on the last question ("and France?") |
| thread | One conversation: a list of turns kept for one user |
| turn | One message and its answer |
| standalone question | A question that makes sense alone, with nothing carried over |
| slot | One part of a question: a value (France), a time (last month), or a measure (sales) |
| pipeline | The shared code that turns a question into a checked answer (`chat.ask`) |
| audit log | A file that records every question asked and what was done |
| cue word | A word that signals a follow-up: and, also, what about |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Code:** `agentic_reporting/agents/sales_chat/followup/` (the rules), `agentic_reporting/agents/sales_chat/session/`
(`ask_as`: one turn), small changes in `agentic_reporting/agents/sales_chat/chat/` (`audit_extra`, the
`limited` status, the CLI flags).

**The rules, tried in order** (`followup.rewrite`):

| Rule | When | What the standalone question is |
|---|---|---|
| 2a. pick an option | the last turn asked back (clarify, or not understood with options), and the message is a number ("2", "option 2", "#2"), an ordinal ("the second one", first to fifth), the whole label, or words found in exactly one option (a metric option also counts its name and synonyms; "usd" also matches "dollar") | a `rephrase` option: that text. A `metric` option: the last question again, with `metric=<name>` |
| 2b. change a slot | the last turn was answered; the message names no metric; it has a value or a time phrase; every other word is in `FILLER` | the last question with: a value of the same column replaced at its exact position; a value of a new column added as ", for <value>" before the final "?"; the time phrase replaced, or added. "in" is put before a bare year, quarter or month |
| 2c. change the measure | the last turn was answered; the message starts with a cue (`CUE_RE`: and, also, then, now, instead, plus, what about, how about, what of, same for, same but, vs, versus); it names a metric (or the ambiguous word "margin"); no value and no time phrase | the last question with its metric words replaced by the message's metric words |
| 2d. new question | anything else | the message itself; nothing carried over |

If the message started with a cue word and named no measure, or had the shape of 2b or 2c,
but the rule could not be applied safely, the answer is `clarify`: "I could not carry your
last question over. Please ask the full question.", with one option: the last question, to
edit.

**When 2b or 2c refuses (falls to 2d):**
* the old words cannot be found exactly once (outside the value names), so no guess;
* the last question named two values of the column being changed ("France and Germany");
* the message names two values of one column;
* the last question compares two periods and the message names one period (which one?);
* the metric words of the last question are not one run of words;
* the read-back check fails.

**The read-back check** (`recheck` in `followup/carry_over.py`): the rewritten text is parsed with the same code
(value index, time rules, schema linking). Its (values, time phrase, metric, ambiguous word)
must equal exactly what was intended. Tested by breaking the edit on purpose
(`test_the_recheck_drops_a_wrong_rewrite`).

**`FILLER`** (one constant): and also then now instead plus what about how for in on of at to
the a an same only just please show me tell give vs versus with was were is are it that those
them again too but one option many much did do does there. Not in it on purpose: not,
except, without, by.

**Cases that break a naive text replace, all tested:** "Red" inside "Road-150 Red, 44";
"Bikes" inside "Mountain Bikes"; the same value twice; a year twice; a question with no "?";
"this quarter vs last year" then "and last quarter?"; "and not France?".

**Other details:**
* A command turn ("remember ...") is never carried over.
* A metric picked from options (2a) is stored in the turn (`metric_choice`) and kept by a
  later 2b follow-up; a 2c follow-up drops it.
* Forecast questions need no special case: "next quarter" is read as a time phrase, and the
  forecast route parses the rewritten text as it always does.

**One turn, in order** (`session.ask_as`): 1. rate limit, then the daily budget; 2. thread
(new, or the caller's own); 3. memory and preference commands (ADR-0022); 4. saved terms,
then follow-up, then default scope; 5. `chat.ask(standalone)`, with `Read as: "..."` and the
rewrites first in `assumptions`; 6. save the turn and write the audit line.

**Threads:** stored as `kind="thread"` (key: a random id, `uuid4().hex`; title: the first
message, cut to 80 characters; created, updated, number of turns) and `kind="turn"` (key
`<thread>.<turn, 4 digits>`; message, standalone question, status, route, answer text cut to
2000 characters, metric, filters, time range, options, rewrites, the SQL's sha256; never the
rows). At most 50 turns per thread, then "start a new thread". Someone else's thread id, a
made-up id and an id with bad characters all get the same text.

**Audit:** the existing hash-chained JSONL line gains `user`, `thread`, `turn` and `message`
(the raw message). `question` is the standalone question. The chain is unchanged.

**Limits** (`session.Limits`): 20 questions a minute, 200 calls a day, $0.50 a day per user;
env `CHAT_RATE_PER_MIN`, `CHAT_DAILY_CALLS`, `CHAT_DAILY_USD`. Over a limit: status
`limited`, exit code 5, no model call, the text says which limit and when it resets (the
next minute, or 00:00 UTC).

**Eval** (`python -m eval.chat_threads_eval`, offline): 8 conversations, 2 users, 23 turns,
all as expected. Negative controls: with carry-over switched off, 8 of 8 follow-up turns
lose their answer; with the owners swapped, 2 of 2 saved terms or defaults do not apply.
Four reference numbers were also checked by hand against the two fact tables directly.
No real model has been run on it yet.

**Identity** is still claimed on the command line (`--user`, `$REPORT_USER`; ADR-0019).

</details>
