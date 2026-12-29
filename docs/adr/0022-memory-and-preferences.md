# 22. What may the chatbot remember about one user?

**In one line:** Only what the user told it to, and every use is shown as a change to the question.

## The problem
Users want shortcuts: "MTB" for Mountain Bikes, or "always Germany" for a country manager.
But a bot that quietly remembers things is hard to trust. If one user's private meaning
changed a shared word like "sales", two people would see different numbers for the same
question.

## What we chose

```mermaid
flowchart LR
    A["remember that MTB means Mountain Bikes"] --> B{Checked against the shared words}
    B -- new word, one clear meaning --> C[Saved for this user only]
    B -- shared word like sales --> D[Refused, with the reason]
    C --> E["Later: sales of MTB becomes sales of Mountain Bikes"]
    E --> F[Shown to the user, then asked]
```

- Memory is written only when the user says so. Nothing is learned from behaviour.
- A saved word must mean exactly one known name or one known measure.
- A word that already means something to everyone cannot be changed.
- A default scope ("my default is Germany") is added to a question that names no territory.
- Each saved word or default that is used is shown, so the user sees what was asked.

## Why not another way
| Other way | Why we did not pick it |
|---|---|
| Learn from what the user does | The user cannot see or undo it; answers change without warning |
| Free notes added to the model's prompt | A model could read them any way; nothing checks them |
| A personal meaning for a shared word | Two users' numbers would disagree for the same words |

## What it cannot do yet
- There is no "ignore my default just this once": clear it, ask, then set it again.
- Matching is English and whole words only.
- "You asked before" suggestions use a fake word-matching model; no real one is measured.

## Try it
```
pytest -q tests/agents/sales_chat/test_memory.py tests/agents/sales_chat/test_preferences.py tests/agents/sales_chat/test_session.py
python -m eval.chat_threads_eval
```

## In short
> "The bot remembers only what a user explicitly tells it, and only for that user. A saved
> word is checked against the shared vocabulary, so nobody can give 'sales' a private
> meaning. When a saved word or default is used, it shows up as a rewrite of the question,
> so the answer still comes from the same shared pipeline as everyone else's."

## New words
| Word | Meaning |
|---|---|
| saved term | A user's own short word for one known thing ("MTB" = Mountain Bikes) |
| shared vocabulary | The words everyone's questions are read with: names, measures, time words |
| measure, metric | A number the company defines once, like total sales |
| ambiguous | Has two meanings; "margin" can be dollars or a percent |
| default scope | A value added to every question that does not name its own (Germany) |
| embedding | A list of numbers for a text, so similar texts can be found |
| owner | Whose item it is; here always one user (see decision 19) |

<details>
<summary>Exact rules and numbers (open when you need them)</summary>

**Code:** `agentic_reporting/agents/sales_chat/memory.py` (saved terms), `agentic_reporting/agents/sales_chat/preferences.py`
(default scope), `agentic_reporting/agents/sales_chat/session.py` (commands, "you asked before", "forget
everything").

**Commands** (regexes, no model; tested in `test_commands_are_parsed_by_regex`):
"remember that X means Y", "remember: X = Y", "remember X is Y", "when I say X I mean Y",
"forget X", "forget everything" (then "yes" or "1"), "what do you remember?",
"set my default [territory] to X", "my default is X", "clear my default [territory]".
Commands are answered with route `memory`, make no model call, and are never carried over
as a follow-up.

**Saving a term** (`memory.save_term`):
* The phrase is 1 to 4 words, and not only common words. A user keeps at most 100 terms.
* The target must resolve, alone, to exactly one value (`idx.match` covers all its words) or
  exactly one metric (`link`: no ask-back, no unknown words, no other table words).
  Otherwise refused, with the closest values and measure names.
* The phrase must be **new** (none of its word stems is a value word, a metric word, a
  table or column word, a time word, or a forecast word), **or** a word the vocabulary lists
  as ambiguous (today only "margin"), with the target one of its options. That is how a user
  settles "margin" once.
* Anything else is refused: "'sales' already means Total sales (USD) for everyone. A personal
  meaning for a shared word would make two users' numbers disagree, so I will not change it."
* Stored as `kind="term"`, key = the phrase in lower case (the id is `term:<key>`).

**Using terms** (`memory.apply_terms`), before anything else in a turn: each saved phrase in
the message (whole words, any case, longest first, one pass) is replaced by its target's
text. A term that settles "margin" is used only where the message still asks back about
"margin", so "gross margin" is never touched. The rewrites get "Used your saved term: MTB =
Mountain Bikes"; `memory_used` gets `term:mtb`.

**Default scope** (`preferences.py`): stored as `kind="pref"`, key `default_scope`; at most
one value per column. The value must be exactly one known value; the column comes from the
value index ("Germany" is read as the sales territory region; the country column is listed
as the other reading). A word like "product" that fits neither is refused. Applied last: when
the question names no value of that column, ", for <value>" is added before the final "?",
and the rewrites get "Used your default scope: Sales territory region = Germany (say 'clear my
default' to remove it)". The rewritten question is read back (the same check as decision 21);
if it does not hold exactly the old parts plus the default, nothing is added and the user is
told. A question naming a value of another column (a group like "Europe") still gets the
default added; that is shown, not hidden.

**"what do you remember?"** lists the terms, the default scope, the number of past threads
and of past questions kept. **"forget everything"** asks first; "yes" then really deletes the
terms, the default scope, the past questions and all other threads with their turns. The
current thread stays. Daily limits are not reset.

**"You asked before"** (only when `Deps.embedder` is set): each answered standalone question
is saved as `kind="asked"`, key = sha256 of the lower-cased question (repeats overwrite),
with its embedding. When an answer is "not understood", up to 2 of the user's own past
questions with similarity at least 0.6 are added as options. The store can only search the
caller's own items. The 0.6 was chosen for the offline fake embedder; no real embedding model
has been measured for this.

**Isolation, tested end to end** (`tests/agents/sales_chat/test_session.py`): another user's thread id gets the
same text as a made-up id; A's term and default do not apply for B; A's rate limit and
budget do not use up B's; B's "what do you remember?" shows nothing of A's; "forget
everything" as B leaves A's memory; a spy store sees only the caller's owner.

</details>
