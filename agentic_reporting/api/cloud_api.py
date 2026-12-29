"""The dev stack's chat API on AWS Lambda: the demo API plus forecast questions (ADR-0023).

    POST /api/ask      {"question": "...", "metric": "<name>"?}  ->  the checked answer as JSON
    GET  /api/health   ->  {"ok", "enabled", "model", "today", "forecast_store"}
    /api/me/..., /api/reports...  ->  the signed-in routes, in ``web_api`` (ADR-0025)

Everything the public demo does (``demo_api``: kill switch, input limits, daily budget, the
CloudFront secret header, the SQL and documents routes) plus the **forecast route**
(ADR-0018): a forecast question is answered from the forecast store through the forecast
MCP tools, with the provider's native tool calling picking the tool.

Where the forecasts come from, chosen by environment variables (Terraform sets them):

* ``FORECAST_MCP_URL`` set: over HTTP from the forecast MCP Lambda (optional,
  ``var.mcp_lambda_enabled``); ``FORECAST_MCP_AUTH=iam`` signs every request.
* else ``ARTIFACTS_BUCKET`` set: the store file in S3 (``FORECAST_KEY``), copied to /tmp and
  refreshed when it changes (``forecasting.remote_store``); tools called in-process.
* else: no forecasts. Forecast questions answer "Forecasts are not set up here", as locally.

Until the pipeline has written a store, forecast questions answer "unavailable", exactly as
a laptop with no store does.

**The graph route** (ADR-0030): ``NEPTUNE_GRAPH_ID`` set → questions about how names relate are
answered from the knowledge graph in Neptune (a graph session, IAM-signed, read-only for this
role). The SQL model writes the Cypher; ``GRAPH_FALLBACK_MODEL`` (DeepSeek V3.2) gets a question
once when the first model's Cypher is refused. Unset → those questions go to the documents.

The handler is ``agentic_reporting.api.cloud_api.lambda_handler``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from agentic_reporting.api.demo_api import Demo, DemoSetup, lambda_setup, route


class CloudApp(Demo):
    """``Demo`` with forecasts. ``store`` is a ``StoreCache`` (or anything with ``current()``
    and ``status()``); ``mcp_url`` switches the tools to the HTTP transport."""

    def __init__(self, setup: DemoSetup, *, store: Any = None, mcp_url: str | None = None) -> None:
        super().__init__(setup)
        self.store, self.mcp_url = store, mcp_url
        self._kg: Any = None

    def knowledge_graph(self) -> Any:
        graph_id = os.environ.get("NEPTUNE_GRAPH_ID")
        if not graph_id:
            return None
        if self._kg is None:
            from agentic_reporting.agents.sales_chat.graph_chat import Graph
            from agentic_reporting.core.providers.router import get_provider
            from agentic_reporting.data.graphdb import NeptuneBackend
            fb = os.environ.get("GRAPH_FALLBACK_MODEL")
            self._kg = Graph(NeptuneBackend(graph_id), self.sql_p,
                             fallback=get_provider("bedrock-converse", fb) if fb else None)
        return self._kg

    def current_forecasts(self) -> Any:
        from agentic_reporting.agents.sales_chat.forecast_chat import Forecasts
        picker = self.sql_p          # the same model that writes SQL picks the forecast tool
        if self.mcp_url:
            return Forecasts(None, picker, transport="http")
        path = self.store.current() if self.store is not None else None
        return Forecasts(str(path), picker) if path else None

    def health(self) -> tuple[int, dict[str, Any]]:
        code, body = super().health()
        if self.mcp_url:
            body["forecast_store"] = {"source": "mcp-lambda"}
        elif self.store is not None:
            body["forecast_store"] = self.store.status()
        else:
            body["forecast_store"] = None
        gid = os.environ.get("NEPTUNE_GRAPH_ID")
        body["knowledge_graph"] = {"store": "neptune", "graph_id": gid} if gid else None
        index = getattr(self.docs, "index", None)
        body["document_index"] = {"store": "s3-vectors", "index": index.name} if index else None
        return code, body


_APP: CloudApp | None = None


def forecast_store_from_env(local: str = "") -> Any:
    """The forecast store in S3, copied to ``local`` (empty: this app's own copy); None without a bucket."""
    bucket = os.environ.get("ARTIFACTS_BUCKET")
    if not bucket:
        return None
    from forecasting.remote_store import S3Object, StoreCache
    key = os.environ.get("FORECAST_KEY", "forecast/forecast_store.sqlite")
    return StoreCache(S3Object(bucket, key),
                      Path(local or os.environ.get("FORECAST_LOCAL", "/tmp/forecast/forecast_store.sqlite")),
                      check_seconds=float(os.environ.get("FORECAST_CHECK_SECONDS", "300")))


def _app() -> CloudApp:
    global _APP
    if _APP is None:
        mcp_url = os.environ.get("FORECAST_MCP_URL") or None
        _APP = CloudApp(lambda_setup(), store=None if mcp_url else forecast_store_from_env(),
                        mcp_url=mcp_url)
    return _APP


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """API Gateway HTTP API (payload 2.0). The signed-in routes (``/api/me/...``,
    ``/api/reports...``, ADR-0025) go to ``web_api`` first; the public ones to ``route``."""
    from agentic_reporting.api import web_api
    if web_api.is_web_path(event.get("rawPath", "")):
        return web_api.handle(event, _app)
    return route(event, _app)
