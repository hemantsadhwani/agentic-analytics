# Session: one person's conversation with the chat

`chat/` answers one full question and remembers nothing. This folder adds the person: their limits, their
**thread** (one conversation), the words they saved, and follow-ups such as "and France?". It turns each
message into one full question, shows that question, and asks it like anybody's. So two people who ask the
same thing get the same answer. The six steps are in the text at the top of `__init__.py`.

## Start reading here
1. `turn.py`: `ask_as`, one turn from start to finish. The steps are numbered.
2. `records.py`: `Deps`, what a turn needs, and `Turn`, what it gives back.

## The flow
1. `ask_as` checks the person's limits, then finds or starts the thread (`conversations.py`).
2. An order such as "remember MTB means Mountain Bikes" is answered at once (`commands.py`).
3. Anything else becomes one full question: saved words, then the follow-up, then the default scope.
4. That question goes to the chat, and the answer says how the message was read.
5. The turn is saved. Its rows are not kept.

## The files
| File | What it is |
|---|---|
| `turn.py` | `ask_as`: the six steps |
| `records.py` | What a turn needs, what it returns, and where a message arrives |
| `conversations.py` | A person's threads: find, list, delete, and when they expire |
| `commands.py` | Remember, forget, set a default, "what do you remember?" |
| `past_questions.py` | "You asked before": close questions of the same person |
| `cli.py`, `__main__.py` | The command `python -m agentic_reporting.agents.sales_chat.session` |

The saved words themselves are in `../memory.py`, the default scope in `../preferences.py`, and the
follow-up rules in `../followup/`.
