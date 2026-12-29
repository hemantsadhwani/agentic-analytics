# Blocks: what the page draws for one answer

A **block** is data with a type and fixed fields: a sentence, a tile, a chart, a table. The service builds the
blocks from the checked answer. The page only draws them. It never gets HTML and never works out a number.
The rules behind this are in the text at the top of `__init__.py` ([ADR-0031](../../../../docs/adr/0031-web-console-react-spa-typed-blocks-ag-ui.md)).

## Start reading here
1. `contract.py`: every block type, and `AnswerState`, the whole answer.
2. `answer.py`: `blocks_from_answer`, which decides the order of the page.
3. `charts.py`: `figure_blocks`, which picks the figure from the shape of the rows.

## The flow
1. `answer.py` gets the answer as plain data, with its status, text, rows and SQL.
2. No answer (a refusal, a question back) gives a notice or choices, and the work behind it.
3. An answer gives a sentence first (`working.py`), then figures (`charts.py`), then the table.
4. `charts.py` tries the known shapes first (`special_charts.py`), then ordinary rows (`row_charts.py`).
5. An investigation has its own blocks (`investigation.py`).

## The files
| File | What it is |
|---|---|
| `contract.py` | One class per block type, and the JSON Schema made from them |
| `answer.py` | An answer in, its blocks out |
| `charts.py` | Which figure an answer gets, by the shape of its rows |
| `row_charts.py` | Lines over time, bars over names, and a split by both |
| `special_charts.py` | Two periods compared, a forecast with its range, a list of names |
| `figures.py` | Totals, shares and changes that code works out from the rows |
| `cells.py` | What each column holds (time, label, number), and its name in plain words |
| `working.py` | The sentence shown, and the work behind it |
| `investigation.py` | The plan, one finding per task, and what did not finish |
| `__main__.py` | Prints the contract as JSON Schema (`--schema`) |

**A change to `contract.py`** changes the page's types. Run `npm run gen` in `web/`, or CI fails. A docstring on
a block class counts as a change: it is part of the schema.
