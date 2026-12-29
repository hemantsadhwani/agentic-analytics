"""One question to the planner model: a typed reply, checked by code, with one repair."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from agentic_reporting.agents.investigation.limits import CapReached
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.core import tracing


@dataclass(frozen=True)
class ModelAsk:
    """One request to the planner model; ``prompt`` names the file that ``system`` was filled from."""
    prompt: str
    system: str
    user: str
    schema: type[BaseModel]
    max_tokens: int


def _call(run: Run, ask: ModelAsk, problems: list[str] | None, previous: str | None) -> BaseModel:
    """One forced-tool-use call through the metered planner; raises on any failure."""
    content = ask.user
    if problems:
        content += ("\n\nREPAIR: your previous answer was rejected: " + json.dumps(problems)
                    + f"\nPrevious answer: {previous or ''}\nAnswer again, fixing every problem.")
    with tracing.using(run.pb.prompts[ask.prompt]):
        resp = run.planner.complete(system=ask.system, max_tokens=ask.max_tokens, schema=ask.schema,
                                    messages=[{"role": "user", "content": content}])
    if isinstance(resp.parsed, BaseModel):
        return resp.parsed
    return ask.schema.model_validate_json(resp.text)


def ask_model(run: Run, ask: ModelAsk, validate: Any, extra_problems: list[str] | None = None
              ) -> tuple[Any, str, list[str], dict[str, Any]]:
    """The model, then ``validate(parsed) -> (value, problems)``, ONE repair with the problems
    quoted. Returns ``(value or None, source, problems, record)``; source is ``model``,
    ``repaired`` or ``failed``. A cap stops at once (``failed``, the cap in the record)."""
    rec: dict[str, Any] = {"attempts": []}
    problems = list(extra_problems or []) or None
    previous: str | None = None
    for attempt in range(2):
        try:
            parsed = _call(run, ask, problems if attempt else None, previous)
        except CapReached as e:
            rec["cap"] = e.kind
            rec["attempts"].append({"error": f"cap: {e}"})
            return None, "failed", [str(e)], rec
        except (ValidationError, ValueError) as e:
            problems = [f"the reply did not fit the schema: {str(e)[:300]}"]
            previous = None
            rec["attempts"].append({"error": problems[0]})
            continue
        except Exception as e:  # noqa: BLE001  any model failure falls back to code
            rec["attempts"].append({"error": f"{type(e).__name__}: {str(e)[:200]}"})
            return None, "failed", [f"{type(e).__name__}: {str(e)[:200]}"], rec
        value, problems = validate(parsed)
        rec["attempts"].append({"reply": parsed.model_dump(), "problems": problems})
        if not problems:
            return value, "repaired" if attempt else "model", [], rec
        previous = parsed.model_dump_json()
    return None, "failed", problems or [], rec
