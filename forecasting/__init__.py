"""Demand forecasting for the reporting product: batch forecasts in a store, read over MCP.

    python -m forecasting.pipeline --db samples/adventureworks.sqlite     # train, gate, write the store
    python -m forecasting.mcp_server --store forecasting/out/forecast_store.sqlite   # serve it (stdio)

The pipeline computes; the store keeps; the MCP server only reads. A report section that asks
for a forecast gets a table, and that table goes through the same number checker as SQL rows.
``contracts.py`` is the one place the names, levels and table shapes are written down.
"""
