"""The documents route: find the passages, then answer from them with citations."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.core import progress
from agentic_reporting.data.documents import Documents

# A named model or subcategory narrows the document search; a category word (a quarter of the
# catalogue, usually just a noun: "how many bikes does the Hitch Rack carry") does not.
FILTER_COLUMNS = frozenset({"DimProduct.ModelName",
                            "DimProductSubcategory.EnglishProductSubcategoryName"})


def entity_terms(matches: list[Any], chunks: list[Any]) -> dict[str, list[str]]:
    """Value matches that narrow the document search (columns the chunks are tagged with)."""
    cols = {col for c in chunks for col in c.entities} & FILTER_COLUMNS
    filters: dict[str, list[str]] = {}
    for m in matches:
        if m.column in cols:
            filters.setdefault(m.column, []).append(m.value)
    return filters


def documents_answer(question: str, matches: list[Any], docs: Documents,
                      readers: frozenset[str] | None = None) -> ChatAnswer:
    """A question answered from the documents its reader may see, with citations."""
    from agentic_reporting.agents.sales_chat.rag import answer_from_documents
    from agentic_reporting.data.doc_index import SearchScope
    entities = entity_terms(matches, docs.chunks)
    assumptions: list[str] = []
    embed_cost = 0.0
    if docs.index is not None:
        with progress.stage("retrieve"):
            scope = SearchScope(entities=entities, readers=set(readers or ()))
            r = docs.index.retrieve(question, k=docs.k, scope=scope)
        embed_cost = r.embed_cost_usd     # this call's own cost (calls may overlap)
        passages = [h.chunk for h in r.hits]
        assumptions.append("searched the document index (keyword + vector, rank fusion); "
                           f"the top {len(passages)} went to the model")
        if r.filtered_by:
            assumptions.append("only chunks about " + "; ".join(
                f"{', '.join(v)}" for v in r.filtered_by.values()))
    else:
        passages = docs.readable(readers)
        assumptions.append(f"all {len(passages)} document chunks went to the model (baseline)")
    res = answer_from_documents(question, passages, docs.provider)
    out = ChatAnswer("answered" if res.found else "not_understood", question,
                     res.text if res.found else
                     "I could not find this in the data or the documents.",
                     assumptions=assumptions, answer_mode=res.answer_mode, route="documents",
                     citations=res.citations, check=res.check, model=res.model,
                     input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                     cost_usd=res.cost_usd + embed_cost)
    return out
