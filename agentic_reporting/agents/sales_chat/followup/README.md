# Follow-up questions

"and France?" means nothing alone. This package turns it into one full question, "What were sales in France last
month?", by code and without a model ([ADR-0021](../../../../docs/adr/0021-follow-up-questions-in-code.md)).
The rest of the chat then sees an ordinary question.

A **slot** is one part of a question that can be swapped: a value, the time phrase, or the metric words.

## Start reading here
1. The text at the top of `__init__.py`: the four rules (2a to 2d) and the re-check.
2. `carry_over.py`: `rewrite`, which tries them in order.

## The flow
1. `rewrite` gets the message and the last turn of the same thread.
2. Did the last turn offer options? `options.py` finds the one picked (2a).
3. Else `slots.py` reads the slots of both questions, and `changes.py` swaps the changed ones (2b, 2c).
4. The new question is read again. It must hold exactly the slots that were meant.
5. If not, the chat asks for the full question (2d).

## The files
| File | What it is |
|---|---|
| `carry_over.py` | The rules in order, the re-check, and the sentence that says what was carried over |
| `options.py` | Which offered option the user picked |
| `changes.py` | Swaps a value, the time phrase or the metric words inside the last question |
| `slots.py` | What a question asks for, and where each part sits in its text |
