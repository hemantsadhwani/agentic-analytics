"""The model call: it writes the query, and gets one repair turn that names every broken rule."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from agentic_reporting.agents.sales_chat.text_to_cypher.guard_rules import CypherRefused, violations
from agentic_reporting.agents.sales_chat.text_to_cypher.names import missing_names, name_violations
from agentic_reporting.core import prompts, tracing
from agentic_reporting.core.providers.base import Provider
from agentic_reporting.data.graphdb import GraphSchema

CYPHER_MAX_TOKENS = 600
QUESTION_MARKER = "QUESTION:"          # the same marker as sql_writer, so the fakes read it alike
NAMES_MARKER = "RESOLVED_NAMES_JSON:"
REPAIR_MARKER = "REPAIR:"

CYPHER_PROMPT = prompts.load("sales_chat", "text_to_cypher")

# Shown to the model. tests/data/test_graphdb.py runs each one through the guard and the graph
# database, so an example cannot drift from the schema.
EXAMPLES = [
    ("Which product models are in the Clothing category?",
     "MATCH (m:ProductModel)-[:IN_PRODUCT_SUBCATEGORY|IN_PRODUCT_CATEGORY*1..2]->"
     "(:ProductCategory {name: 'Clothing'}) RETURN DISTINCT m.name"),
    ("How many resellers in Ontario are a Value Added Reseller?",
     "MATCH (r:Reseller)-[:LOCATED_IN]->(:StateProvince {name: 'Ontario'}) "
     "MATCH (r)-[:HAS_BUSINESS_TYPE]->(:ResellerBusinessType {name: 'Value Added Reseller'}) "
     "RETURN count(DISTINCT r)"),
]


# The shape of the model's reply. No docstring: it would become part of the schema the model reads.
class CypherAnswer(BaseModel):
    cypher: str = Field(min_length=1)
    rationale: str = ""


@dataclass
class WrittenCypher:
    """A query that passed every rule, who wrote it, what it cost, and what was repaired."""
    cypher: str
    rationale: str
    provider: str
    model: str
    cost_usd: float
    input_tokens: int = 0
    output_tokens: int = 0
    repaired: bool = False
    repair_reasons: list[str] = field(default_factory=list)
    first_cypher: str | None = None


def system_prompt(schema: GraphSchema) -> str:
    """The writer's prompt, filled with this graph's schema and the examples."""
    examples = "\n".join(f"  Q: {q}\n  {json.dumps({'cypher': c})}" for q, c in EXAMPLES)
    return prompts.fill(CYPHER_PROMPT, schema=schema.describe(), hierarchy=schema.hierarchy_pattern(),
                        depth=schema.max_depth, examples=examples)


def user_message(question: str, names: list[dict[str, Any]]) -> str:
    """The question and the names code resolved in it."""
    return "\n".join([QUESTION_MARKER, question.strip(), "", NAMES_MARKER, json.dumps(names, sort_keys=True)])


def _ask(provider: Provider, schema: GraphSchema, messages: list[dict]) -> tuple[CypherAnswer, Any]:
    """One structured call: the answer, and the reply with its tokens and cost."""
    with tracing.using(CYPHER_PROMPT):
        resp = provider.complete(system=system_prompt(schema), messages=messages,
                                 max_tokens=CYPHER_MAX_TOKENS, schema=CypherAnswer)
    answer = (resp.parsed if isinstance(resp.parsed, CypherAnswer)
              else CypherAnswer.model_validate_json(resp.text))
    return answer, resp


def _repair_turn(previous: str, why: str) -> list[dict[str, str]]:
    """The model's own query back to it, and what was wrong with it."""
    ask = f"{REPAIR_MARKER} {why}. Rewrite it and return the JSON object only."
    return [{"role": "assistant", "content": previous}, {"role": "user", "content": ask}]


def _problems(cypher: str, schema: GraphSchema, names: list[dict[str, Any]]) -> list[str]:
    """Every broken rule: the guard's, then the names left out, then the names that do not belong."""
    out = violations(cypher, schema)
    out += [f"the name {v!r} is not used as a string literal" for v in missing_names(cypher, names)]
    out += name_violations(cypher, names, schema)
    return out


def write_cypher(question: str, names: list[dict[str, Any]], schema: GraphSchema, provider: Provider,
                 error: tuple[str, str] | None = None) -> WrittenCypher:
    """One structured call; at most one repair that names every broken rule; raises ``CypherRefused``.

    ``error=(cypher, message)``: the previous query failed in the graph database; the model sees
    the error once.
    """
    messages = [{"role": "user", "content": user_message(question, names)}]
    if error:
        messages += _repair_turn(json.dumps({"cypher": error[0]}),
                                 f"The graph database rejected that query: {error[1][:300]}")
    answer, resp = _ask(provider, schema, messages)
    cost, tin, tout = resp.cost_usd, resp.input_tokens, resp.output_tokens
    problems, first, repaired = _problems(answer.cypher, schema, names), answer.cypher, False
    reasons = list(problems)
    if problems:
        repaired = True
        messages += _repair_turn(answer.model_dump_json(),
                                 "your query breaks these rules: " + "; ".join(problems))
        answer, resp = _ask(provider, schema, messages)
        cost, tin, tout = cost + resp.cost_usd, tin + resp.input_tokens, tout + resp.output_tokens
        problems = _problems(answer.cypher, schema, names)
    if problems:
        raise CypherRefused(f"{resp.provider}/{resp.model} (after one repair): " + "; ".join(problems))
    return WrittenCypher(answer.cypher.strip(), answer.rationale, resp.provider, resp.model, cost, tin, tout,
                         repaired, reasons, first if repaired else None)
