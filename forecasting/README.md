# The forecast job

Once a month it tests several models on past months, keeps the fair winner, and writes a forecast for every product group and region
([ADR-0011](../docs/adr/0011-backtest-and-promotion-gate.md)). Nothing here talks to a person: the product reads the results through **MCP**, the open protocol
for calling a tool ([ADR-0012](../docs/adr/0012-batch-forecasts-read-over-mcp.md)).

Three words used here:
- **Backtest:** forecast the past as if it were the future, then compare.
- **Gate:** the rule that a new model must pass before it replaces the simple one.
- **80% band:** the range around a forecast that should hold 8 of 10 months.

## Start reading here
1. `pipeline.py`: every step of one run, in order.
2. `gate.py`: when a model earns its place.
3. `tools.py`: the five questions the product may ask.

## The flow
1. `panel.py` builds monthly units for each product category and region. `checks.py` stops on bad data.
2. `backtest.py` tests every model of `models.py` and the simple rules of `baselines.py` on past months.
3. `scoring.py` and `gate.py` pick the champion.
4. `production.py` forecasts with it; `intervals.py` adds the band, and `hierarchy.py` sums up to the total.
5. `store.py` writes one read-only file. `mcp_server.py` answers questions from it.

## The files
| File | What it is |
|---|---|
| `pipeline.py` | One run: `python -m forecasting.pipeline --db samples/adventureworks.sqlite --out forecasting/out` |
| `config.py` | Every fixed number, with its reason |
| `panel.py`, `checks.py` | The data, and its checks |
| `models.py`, `baselines.py` | The candidate models, and four simple rules |
| `backtest.py`, `metrics.py`, `scoring.py` | The test on the past, the error measures, one score for each model |
| `gate.py` | The promotion gate |
| `production.py`, `hierarchy.py`, `intervals.py`, `explain.py` | The forecast, its sums, its band and its two reasons |
| `store.py`, `remote_store.py`, `warehouse_store.py` | The results as a file, the file in S3, and the results in the warehouse |
| `contracts.py`, `tools.py` | The shapes, and the five read tools |
| `mcp_server.py`, `mcp_lambda.py`, `client.py` | The MCP server, the same as a Lambda function, and the caller's side |
| `lambda_handler.py` | The job as a Lambda function |
| `registry.py`, `model_card.py` | The record of each training run, and a page about the champion |
| `sql/` | The one query that reads the sales |
| `Dockerfile.lambda`, `requirements-lambda.txt` | The image of the job, and its pinned packages |

`make forecast` runs it offline on the sample data.
