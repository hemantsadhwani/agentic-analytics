# 1. Why not just ask a chatbot for the report?

**In one line:** The model writes the words; code makes sure every number is true.

## The idea
A chatbot writes a good-looking report fast.
But it sometimes gets a number wrong.
A better prompt does not fix this.
So we split the work: the database does the sums, the model writes sentences.
Code checks every number, and a person approves before anything goes out.

## Picture

```mermaid
flowchart LR
    A[Sales database] --> B["Numbers (from SQL)"]
    B --> C[Model writes sentences]
    C --> D[Code checks every number]
    D --> E[Person approves]
    E --> F[Report goes out]
```

## How it works here

| Job | Done by |
|---|---|
| Say what a business number means | People, in a reviewed file |
| Work out the numbers | The database, with SQL |
| Write the sentences | The model |
| Check every number in the sentences | Plain code, no AI |
| Decide if a report goes out | A person |
| Keep a record of what happened | An audit log |

Two parts share one database: scheduled reports and a chatbot.
The model gets very little freedom, on purpose.

## Try it

```
python samples/load_adventureworks.py
python -m agentic_reporting.agents.sales_chat.chat --db samples/adventureworks.sqlite "What were internet sales of Mountain-200 Black, 38 in the Northwest in 2013?"
```

## Common mistakes
- Thinking a better prompt removes wrong numbers. It does not.
- Trusting a newer model to be always right. "Fewer mistakes" is not "none".

## New words

| Word | Meaning |
|---|---|
| model (LLM) | A large language model: software that predicts text. Fluent, not a source of truth. |
| prompt | The text you send to a model. |
| chatbot | A program you ask questions in plain words. |
| SQL | The language used to ask a database for data. |
| audit log | A record of every decision: who, what, when. |
| agent | Software where a model decides the next step. |
| bounded autonomy | The model acts only inside limits that code enforces. |

<details>
<summary>More detail (open when you need it)</summary>

### Why not just ask a chatbot for the report?

Try it. Paste last month's sales table into a chatbot and ask for a summary. You will get a
good-looking paragraph. Now check every number in it against the table. Often one or two
are wrong: a total that is slightly off, a percentage it worked out itself, a month that
belongs to another row.

This is not a bug that a better prompt removes. An LLM predicts likely text. A likely number
is not the same as the correct number. Newer models make fewer mistakes, but "fewer" is not
"none", and nobody can tell which sentence is the wrong one without checking all of them.

So the design question is not "which model writes the best report?" It is:

> How do we use a model for what it is good at (words) and keep it away from what it is
> bad at (being the source of numbers)?

### The split: who does what

| Job | Done by | Why |
|---|---|---|
| Decide what a business number means | People, in a reviewed file | It is a business decision, not a guess |
| Compute the numbers | The database, with SQL | Databases do arithmetic exactly |
| Write the sentences | The model | Fluent, fast, cheap |
| Check every number in the sentences | Plain code (no AI) | It must give the same answer every time |
| Decide if a report goes out | A person | Accountability |
| Record what happened | An audit log | So anyone can check later |

The model is one worker in a line, and it never has the last word.

### Two capabilities, one warehouse

```mermaid
flowchart LR
    W[(Sales warehouse<br/>read-only)]
    M[Governed metrics<br/>specs/metrics.yaml]
    subgraph R [Scheduled reports]
      S[Report spec<br/>SQL per section] --> D[Model writes prose] --> C1[Number checker] --> G[Human approves] --> P[Published + audit row]
    end
    subgraph Q [Chatbot]
      U[Question] --> K[Understand in code] --> X[Model writes SQL] --> V[SQL checked, run] --> C2[Answer checked] --> A[Answer + SQL + audit]
    end
    W --> S
    W --> V
    M --> S
    M --> K
```

**Scheduled reports** run on a timetable: a monthly business review, a weekly operations
report. A person reviewed each query once, so every run is the same computation.

**The chatbot** answers questions nobody planned for. Here the model must write the query,
which is riskier, so more of the work moves into code: understanding the question, checking
the query, checking the answer.

Both share the same warehouse, the same metric definitions, the same number checker and the
same audit idea. That is deliberate. In an enterprise, a report and a chatbot that disagree
about "revenue" destroy trust in both.

### Why "agentic", and how much freedom the model gets

An **agent** is software where a model decides the next step, often by calling tools. More
freedom means more things it can do, and more ways it can go wrong.

This system gives the model very little freedom, on purpose:

* In reports, the steps are fixed (a **workflow**). The model only writes prose.
* In the chatbot, code decides what the question means. The model writes one SQL query, which
  code then checks.

This is called **bounded autonomy**: the model acts only inside limits that code enforces. For
numbers that people make decisions on, that is the right amount. If an interviewer asks "is
this really agentic?", the honest answer is "it is an agentic workflow with bounded autonomy,
because freedom over numbers is the risk."

### The cost of getting it wrong, and of getting it right

* Wrong: one invented number in a board pack. The cost is trust, and it is hard to win back.
* Right: each report costs about $0.0006 and each chatbot answer about $0.00024 in model fees
  (measured, chapter 7). Checking in code costs nothing extra.

The checks are cheap. Skipping them is the expensive choice.

### What you will see in the rest of the guide

The same pattern repeats in every chapter:

1. **Decide in code** whatever can be decided in code.
2. **Give the model the smallest job** that still needs a model.
3. **Check the model's output** with code before anyone sees it.
4. **When unsure, ask a person**, or refuse, but never guess.
5. **Record everything**, so a mistake can be traced.

</details>

Next: [2. The data](02-data.md)
