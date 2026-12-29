# The task store: every forecast review, kept in one table

The demand agent gets reviews to do from another agent, over A2A (a public standard for one agent asking
another). A2A calls each piece of work a **task**. This folder keeps the tasks, and makes sure that two
writers can never undo each other's work. The rules and the shape of the table are in the text at the top
of `__init__.py`.

Two words used everywhere here:
- **Claim:** a small item that says "this is taken": one per message, and one per series and month.
- **Conditional write:** a write the database makes only if the item is still as we read it.

## Start reading here
1. `store.py`: `ReviewStore`, the rules. `create` opens a review, `change` signs one off.
2. `table.py`: what a table must do, and the records it holds.
3. `sqlite.py`: the shorter of the two databases, and the same rules.

## The flow
1. A review arrives: `ReviewStore.create` writes the task and its claims together, or nothing.
2. A claim that is taken raises `Conflict`, which names the review that holds it.
3. The worker moves the task forward with `move`. A task never goes back (`states.may_move`).
4. A write that lost a race is refused (`Stale`), and the caller reads the task again.
5. A review nobody has written to for 15 minutes is marked failed by the next read.

## The files
| File | What it is |
|---|---|
| `store.py` | `ReviewStore`: the rules, over either database. The A2A SDK uses it too |
| `states.py` | Which state may follow which, and a task as text |
| `table.py` | What a table holds and must do, and the two refusals: `Conflict` and `Stale` |
| `dynamo.py` | The table in Amazon DynamoDB, used in the cloud |
| `sqlite.py` | The same table in one SQLite file, for one machine and for tests |

The same tests run against both databases: `tests/demand_agent/test_demand_store.py`.
