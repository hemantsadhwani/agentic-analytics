"""The graph route (ADR-0030): questions about how names relate, answered from the knowledge graph.

    "Which product models are in the Clothing category?"
    "How many resellers in Ontario are a Value Added Reseller?"
    "Which states or provinces roll up to the Europe territory group?"

These questions name no governed metric, so the SQL route has nothing to sum, and documents do
not list every reseller in a province. The knowledge graph holds exactly this: every name and
what it rolls up to, generated from ``specs/entities.yaml`` (ADR-0007), loaded into Amazon
Neptune (``graphdb.NeptuneBackend``).

**When a question comes here (code, no model).** ``is_graph_question``: it asks which / what /
how many / list, it names a kind of thing from the entity spec ("resellers", "subcategories",
"countries"), and it asks how things relate ("in", "roll up to", "belong to", "located in",
"of business type"). The golden graph questions all match; the golden document questions none
(``tests/test_graph_chat.py``). A question the graph route refuses falls through to the
documents route, so a wrong guess here costs one model call, not a wrong answer.

**How it is answered.** ``text_to_cypher.ask``: the names in the question are resolved in code;
the primary model (the SQL model) writes one openCypher query; the guard refuses writes, unknown
labels, unbounded paths and invented names (one repair); it runs read-only (the chat role may
only read the graph). If the primary's query is refused, the fallback model (DeepSeek V3.2,
in-region) gets the question once: in the benchmark that pair answered 24 of 24
(``eval/results/cypher_bench_gemma-3-12b_2026-11-19.json``). The answer text is a template over
the rows: no model writes it, so it cannot misstate a name or a count.

**Cold graph.** The graph is a Neptune graph session: its compute stops when idle and the first
query starts it again. A query slower than ``WAKE_NOTE_MS`` adds a note saying so.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentic_reporting import progress
from agentic_reporting.values import DEFAULT_ENTITIES

WAKE_NOTE_MS = 3000
LIST_SHOWN = 12
_LEAD_RE = re.compile(r"^\s*(?:which|what|how many|list|name|show)\b", re.I)
_RELATION_RE = re.compile(
    r"\b(?:in|within|under|roll(?:s)? up to|rolls? into|belongs? to|located in|part of|"
    r"of business type|come in|comes in|has|have)\b", re.I)


def _plural(word: str) -> str:
    if word.endswith("y") and word[-2:-1] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"


def class_words(entities_path: str | Path = DEFAULT_ENTITIES) -> set[str]:
    """The kinds of thing a question may ask about, from the entity labels: each label's last
    word and last two words, singular and plural ("product model" → model(s), product model(s);
    "state or province" → state(s), province(s)). "colour" also matches "color"."""
    spec = yaml.safe_load(Path(entities_path).read_text(encoding="utf-8")) or {}
    out: set[str] = set()
    for e in spec.get("entities", []):
        label = re.sub(r"\s*\(.*?\)", "", e.get("label", "")).strip().lower()
        for part in label.split(" or "):
            words = part.split()
            for n in (1, 2):
                if len(words) >= n and not (n == 1 and words[-1] in {"type", "segment"}):
                    stem = " ".join(words[-n:])
                    out |= {stem, " ".join(words[-n:-1] + [_plural(words[-1])])}
    out |= {w.replace("colour", "color") for w in out if "colour" in w}
    return {w.strip() for w in out if w.strip()}


_CLASS_RE: dict[str, re.Pattern[str]] = {}


def _class_re(entities_path: str | Path = DEFAULT_ENTITIES) -> re.Pattern[str]:
    key = str(entities_path)
    if key not in _CLASS_RE:
        words = sorted(class_words(entities_path), key=len, reverse=True)
        _CLASS_RE[key] = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b", re.I)
    return _CLASS_RE[key]


def is_graph_question(question: str, entities_path: str | Path = DEFAULT_ENTITIES) -> bool:
    """Asks which / how many, names a kind of thing, and asks how things relate."""
    return bool(_LEAD_RE.search(question) and _class_re(entities_path).search(question)
                and _RELATION_RE.search(question))


@dataclass
class Graph:
    """The graph route's settings: where the graph is and who writes the Cypher."""
    backend: Any                     # graphdb.NeptuneBackend (deployed) or Neo4jBackend
    provider: Any                    # writes the Cypher: the SQL model
    fallback: Any = None             # tried once when the primary's Cypher is refused
    ns: str = "AgenticKG"
    _schema: Any = field(default=None, repr=False)
    _spec: Any = field(default=None, repr=False)

    def schema(self) -> Any:
        if self._schema is None:
            from agentic_reporting.graphdb import build_schema
            self._schema = build_schema()
        return self._schema

    def spec(self) -> Any:
        if self._spec is None:
            from agentic_reporting.ontology import load_spec
            self._spec = load_spec()
        return self._spec


def _cell(v: Any) -> str:
    return f"{v:,}" if isinstance(v, int) and not isinstance(v, bool) else str(v)


def answer_text(columns: list[str], rows: list[list[Any]], truncated: bool) -> str:
    """A template over the rows; no model writes it."""
    if not rows:
        return "The knowledge graph has nothing that matches."
    if len(rows) == 1 and len(rows[0]) == 1 and isinstance(rows[0][0], int):
        return f"{_cell(rows[0][0])}, counted in the knowledge graph."
    items = [r[0] if len(r) == 1 else f"{r[0]} ({', '.join(_cell(x) for x in r[1:])})" for r in rows]
    items = [_cell(x) for x in items]
    shown = ", ".join(items[:LIST_SHOWN])
    more = len(items) - LIST_SHOWN
    lead = f"{'At least ' if truncated else ''}{len(items)} found"
    return f"{lead}: {shown}" + (f", and {more} more." if more > 0 else ".")


def graph_answer(question: str, idx: Any, graph: Graph, db: str | Path | None = None) -> Any:
    """The answered ``ChatAnswer``, or a refused one (the caller then tries the documents)."""
    from agentic_reporting import text_to_cypher as t2c
    from agentic_reporting.chat import ChatAnswer
    from agentic_reporting.graphdb import GraphError
    from agentic_reporting.providers.base import ProviderUnavailable
    from agentic_reporting.understood import entity_line, safe_hierarchy

    schema, spec = graph.schema(), graph.spec()
    attempts = [graph.provider] + ([graph.fallback] if graph.fallback is not None else [])
    errors: list[str] = []
    cost, tin, tout = 0.0, 0, 0
    for n, p in enumerate(attempts):
        t0 = time.perf_counter()
        try:
            w, res = t2c.ask(question, p, graph.backend, schema, idx, spec, graph.ns)
        except (t2c.CypherRefused, GraphError, ProviderUnavailable, ValueError) as e:
            errors.append(f"{getattr(p, 'model', '?')}: {str(e)[:200]}")
            continue
        ms = int((time.perf_counter() - t0) * 1000)
        cost, tin, tout = cost + w.cost_usd, tin + w.input_tokens, tout + w.output_tokens
        notes = ["Answered from the knowledge graph (Amazon Neptune): names and how they relate, "
                 "no sales numbers."]
        if n:
            notes.append(f"The first model's query was refused ({errors[0]}); the fallback model "
                         "wrote this one.")
        if ms > WAKE_NOTE_MS:
            notes.append(f"The graph was idle and started for this question ({ms / 1000:.1f} s); "
                         "the next questions are faster.")
        matches = idx.match(question)
        h = safe_hierarchy(db, idx)
        with progress.stage("write_answer"):
            text = answer_text(res.columns, res.rows, res.truncated)
        return ChatAnswer("answered", question, text,
                          route="graph", cypher=res.cypher, columns=res.columns, rows=res.rows,
                          truncated=res.truncated, assumptions=notes,
                          understood=[entity_line(m, h) for m in matches], answer_mode="template",
                          sql_repaired=w.repaired, repair_reasons=w.repair_reasons, model=w.model,
                          input_tokens=tin, output_tokens=tout, cost_usd=round(cost, 8))
    return ChatAnswer("refused", question, "The knowledge graph could not answer this safely: "
                      + "; ".join(errors), route="graph")
