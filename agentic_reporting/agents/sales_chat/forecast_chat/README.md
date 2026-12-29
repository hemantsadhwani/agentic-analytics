# Forecast questions

"What demand do we expect for Bikes in Germany next quarter?" is answered by a forecast tool, not by SQL.
The tools sit behind **MCP** (Model Context Protocol, a standard way for a model to call tools). A model picks
the tool. Code finds every value, and checks the pick before the call
([ADR-0018](../../../../docs/adr/0018-forecast-questions-in-chat.md)).

## Start reading here
1. The text at the top of `__init__.py`: the six steps, with their reasons.
2. `route.py`: `forecast_answer`, the steps in order.

## The flow
1. `time_words.py` decides by a word list whether this is a forecast question.
2. `names.py` finds the category, the territory and the unit, or refuses in plain words.
3. `tool_offer.py` narrows the tools to the ones that fit; `tool_pick.py` lets the model pick, and checks the pick.
4. `route.py` calls the tool.
5. `sentences.py` writes the answer in code; for an unknown table `model_sentence.py` asks a model and checks it.

## The files
| File | What it is |
|---|---|
| `route.py` | A forecast question in, a `ChatAnswer` out |
| `time_words.py` | Is it a forecast question, and which months does it mean? |
| `names.py` | The names in the question, and the refusals when a forecast does not exist for them |
| `tool_offer.py` | Which tools fit what was named and what is asked |
| `tool_pick.py` | The model's pick, checked by code, with one repair turn |
| `sentences.py` | The sentence for each of the five known tools, written by code |
| `model_sentence.py` | The sentence for any other table, written by a model and checked |
