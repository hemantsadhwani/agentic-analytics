"""The models, documents and forecasts a question is asked with, chosen by name."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentic_reporting.data.documents import Documents


def get_providers(name: str, db: str | Path) -> tuple[Any, Any]:
    """The model that writes SQL and the one that writes the answer: the same one, or two offline fakes."""
    if name == "fake":
        from agentic_reporting.core.providers.fake import FactsFakeProvider, FakeSQLProvider
        return FakeSQLProvider(extra=golden_sql(db)), FactsFakeProvider()
    from agentic_reporting.core.providers.router import get_provider
    p = get_provider(name)
    return p, p


def golden_sql(db: str | Path) -> dict[str, tuple[str, list[str]]]:
    """The reference SQL of the golden chat questions for this sample (the offline fake)."""
    path = (Path(__file__).resolve().parents[4] / "eval" / "datasets" / "golden"
            / f"chat_questions_{Path(db).stem}.json")
    if not path.is_file():
        return {}
    from agentic_reporting.core.providers.fake import question_key
    data = json.loads(path.read_text(encoding="utf-8"))
    return {question_key(q["question"]): (q["reference_sql"], [q["expected_metric"]])
            for q in data["questions"] if q.get("reference_sql")}


def documents_for(db: str | Path, mode: str, provider: Any, embedder_name: str = "fake") -> Documents | None:
    """The documents route for ``db``. Mode "retrieve" searches the shared index, which the deploy
    fills (``infra/document_index.py``); an index in memory is new and empty, so it is filled here."""
    if mode == "off":
        return None
    from agentic_reporting.data.documents import load_chunks
    chunks, _ = load_chunks(db)
    if not chunks:
        return None
    if mode == "all":
        return Documents(chunks, provider)
    from agentic_reporting.data.doc_index import open_index
    from agentic_reporting.data.embeddings import get_embedder
    index = open_index(Path(db).stem, get_embedder(embedder_name))
    if index.in_memory:
        index.sync(chunks)
    return Documents(chunks, provider, index)


def default_forecast_store() -> str:
    """``$FORECAST_STORE``, else the store this repo's own pipeline wrote, else "off"."""
    import os
    if os.environ.get("FORECAST_STORE"):
        return os.environ["FORECAST_STORE"]
    path = Path(__file__).resolve().parents[4] / "forecasting" / "out" / "forecast_store.sqlite"
    return str(path) if path.is_file() else "off"


def forecasts_for(store: str, provider: str, model: Any) -> Any:
    """The forecast route's settings: the store, and who picks the tool (the offline fake
    picker with ``--provider fake``, else the same model that writes SQL)."""
    if not store or store == "off":
        return None
    from agentic_reporting.agents.sales_chat.forecast_chat import Forecasts
    if provider == "fake":
        from agentic_reporting.core.providers.fake import FakeToolPicker
        return Forecasts(store, FakeToolPicker())
    return Forecasts(store, model)
