# The planner of an investigation: who looks at what

An investigation has two rounds. In round 1 the planner hands out up to six small jobs. In round 2 it
looks at what round 1 found and hands out up to four more. A model suggests the jobs. Code checks every
suggestion, adds what must always run, and has a standard plan ready when the model fails.

Three words used everywhere here:
- **Ask:** what one job is asked to do, in plain words with no numbers. Code adds every number.
- **Mover:** a part that moved with the total, such as "Bikes", with its share of the whole change.
- **Playbook:** the written rules of an investigation, in `skills/investigate-a-change/`.

## Start reading here
1. `round_one.py`: `plan`, the first round.
2. `round_two.py`: `follow_up`, the second round.
3. `model_call.py`: `ask_model`, the one way the model is asked: a typed reply and one repair.

## The flow
1. `round_one.py` puts the standard splits first. They need no model.
2. `available.py` says which specialists can run here, and why not.
3. The model plans the rest. `asks.py` checks the words, and a bad plan gets one repair.
4. After round 1, `moved_parts.py` ranks the parts that moved.
5. `round_two.py` asks the model what to look at next, and `round_two_tasks.py` adds what the playbook wants.

## The files
| File | What it is |
|---|---|
| `round_one.py` | The first plan: standard splits, the model's tasks, or the standard plan |
| `round_two.py` | The follow-up: the model's tasks, checked, or the standard follow-up |
| `round_two_tasks.py` | Round 2's tasks as code builds them, and the playbook's own additions |
| `moved_parts.py` | The parts that moved, ranked, and how each can be split again |
| `available.py` | Which specialists can run for this question |
| `asks.py` | The rules for an ask: plain words, no number, no cause |
| `model_call.py` | One question to the planner model, checked, with one repair |

`_drill_cuts` is on the public list in `__init__.py` because `../code_first.py` and `../long/` use it.
