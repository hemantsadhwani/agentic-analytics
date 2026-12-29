# Stored state

One small interface over four databases ([ADR-0020](../../../docs/adr/0020-one-state-interface-four-stores.md)). Threads, cases, tickets, feedback and
audit rows are all items in it. Each has an **owner**, a **kind** and a **key**, and nobody reads an item without naming its owner
([ADR-0019](../../../docs/adr/0019-users-and-isolation.md)).

## Start reading here
1. `__init__.py`: how a store is opened, by one address.
2. `base.py`: what every store can do, and the checks they share.

## The flow
1. `store_from_env` opens the state table in the cloud (`STATE_TABLE`), else the address in `STATE_STORE`.
2. `put` writes an item. It can say "only if it is new", or "only if this number rises": so a case never goes back.
3. `get` reads one, and `query` reads many of one owner and kind, newest first or by key.
4. `add` counts, safely when two ask at once, and can stop at a limit. `nearest` finds items by meaning.
5. An item with an end time is not given back after it.

## The files
| File | Address | Used for |
|---|---|---|
| `base.py` | | the interface and the shared checks |
| `dynamodb.py` | `dynamodb://<table>` | the cloud |
| `sqlite.py` | `sqlite:///<file>` | your own computer |
| `postgres.py` | `postgresql://...` | a database of your own |
| `memory.py` | `memory://` | tests |

One test file runs the same checks on all of them: `tests/core/test_store_contract.py`.
