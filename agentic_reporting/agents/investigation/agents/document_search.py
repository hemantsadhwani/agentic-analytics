"""The documents specialist: a model cites what answers the question; code writes the lines."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.investigation.agents.promotions import eligible
from agentic_reporting.agents.investigation.lines import Lines, plain_label
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import Found, Result, Task
from agentic_reporting.agents.investigation.wire import WireFinding, WireSource
from agentic_reporting.core import progress
from agentic_reporting.data.doc_index import SearchScope

DOC_K = 6


def doc_question(run: Run, task: Task) -> str:
    """The question put to the documents, written by code from the scope and the periods."""
    what = plain_label(run.scope.metric_label).lower()
    flt = "; ".join(f"{f.label} {', '.join(f.values)}" for f in run.scope.filters)
    about = f"{what}{' (' + flt + ')' if flt else ''}"
    if task.terms:
        about += f", and {', '.join(task.terms)}"
    return (f"Which promotions or notes about the data concern {about} between "
            f"{run.periods.a.start} and {run.periods.b.end}?")


def doc_line(c: Any, promos: dict[str, dict[str, Any]], ln: Lines) -> str:
    """One document as a line of the finding, its facts from the warehouse row."""
    if c.source == "promotion":
        r = promos[c.entities["DimPromotion.EnglishPromotionName"]]
        ln.name(r["name"])
        return (f"Promotion {r['name']}: {r['type']}, for {r['category']}, "
                f"{ln.pct('disc', 100 * float(r['discount_pct']), signed=False)} discount, "
                f"ran {r['start']} to {r['end']} [{c.id}].")
    return f"Data note: {c.title.split(', ', 1)[-1]} [{c.id}]."


def documents(run: Run, task: Task) -> Result:
    """The promotions and data notes that may explain the change, each with its source."""
    candidates, promos = eligible(run, task)
    naming = ", ".join(task.terms)
    run.board.step(task, f"{len(candidates)} promotions or data notes in the two periods"
                   + (f", naming {naming}" if task.terms else ""))
    finding = WireFinding(task_id=task.id, agent="documents", status="nothing",
                          title="Promotions and data notes" + (f" for {naming}" if task.terms else ""))
    record: dict[str, Any] = {"eligible": [c.id for c in candidates]}
    if not candidates:
        finding.lines = ["No promotion or data note was recorded for this scope in the two periods."]
        return Result(task.id, "done", found=[Found(wire=finding)], record=record)
    question = doc_question(run, task)
    finding.queries = [question]
    passages = _passages(run, task, question, candidates)
    cited, finding.note = _cited(run, question, passages, record)
    keep = _kept(task, candidates, _in_order(passages, cited), record)
    if not keep:
        finding.lines = ["The promotions and data notes of the two periods say nothing about this scope."]
        return Result(task.id, "done", found=[Found(wire=finding)], record=record)
    numbers = Lines(run.scope)
    finding.status = "ok"
    finding.lines = [doc_line(c, promos, numbers) for c in keep]
    finding.sources = [WireSource(id=c.id, title=c.title) for c in keep]
    record["not_cited"] = len({c.id for c in candidates} - {c.id for c in keep})
    finding.note = _with_not_cited(finding.note, record["not_cited"])
    rows = [promos[c.entities["DimPromotion.EnglishPromotionName"]] for c in keep
            if c.source == "promotion"]
    return Result(task.id, "done", found=[Found(wire=finding, rows=rows)], record=record)


def _passages(run: Run, task: Task, question: str, candidates: list[Any]) -> list[Any]:
    """The candidates the model reads: the closest to the question, else the first ``DOC_K``."""
    if run.docs.index is None:
        return candidates[:DOC_K]
    with progress.stage("retrieve"):
        search = SearchScope(only={c.id for c in candidates})
        found = run.docs.index.retrieve(question, k=DOC_K, scope=search)
    run.meter.add_cost(task.id, found.embed_cost_usd)
    return [hit.chunk for hit in found.hits] or candidates[:DOC_K]


def _cited(run: Run, question: str, passages: list[Any], record: dict[str, Any]) -> tuple[list[str], str]:
    """The ids the model cites, and a note. When the model fails, code lists every passage instead
    and the note says so."""
    from agentic_reporting.agents.sales_chat.rag import answer_from_documents
    try:
        # only the citations are kept: the lines are written by code (ADR-0035)
        answer = answer_from_documents(question, passages, run.docs.provider, citations_only=True)
        cited = [c["id"] for c in answer.citations] if answer.found else []
        record.update(answer_mode=answer.answer_mode, model=answer.model, problems=answer.problems,
                      cited=cited)
        if not answer.found and answer.problems:          # the model failed, not "nothing found"
            raise RuntimeError("; ".join(answer.problems)[:200])
    except Exception as e:  # noqa: BLE001  the documents are listed by code instead
        record["error"] = (f"listed by code: the documents model did not answer "
                           f"({type(e).__name__}: {str(e)[:120]})")
        return [c.id for c in passages], record["error"]
    return cited, ""


def _in_order(passages: list[Any], cited: list[str]) -> list[Any]:
    """The cited passages, in the order they were cited."""
    by_id = {c.id: c for c in passages}
    return [by_id[i] for i in cited if i in by_id]


def _kept(task: Task, candidates: list[Any], keep: list[Any], record: dict[str, Any]) -> list[Any]:
    """The cited passages. A search on the movers' names also keeps a promotion that names one."""
    if not task.terms:
        return keep
    have = {c.id for c in keep}
    named = [c for c in candidates if c.source == "promotion" and c.id not in have]
    if named:
        record["named_by_code"] = [c.id for c in named]
    return keep + named


def _with_not_cited(note: str, rest: int) -> str:
    """The note, with how many eligible documents were not cited. It is in the note, not in a line:
    a line holds only numbers the rows support."""
    if not rest:
        return note
    many = "s" if rest != 1 else ""
    return (f"{note} {rest} more promotion{many} or data note{many} in these periods "
            f"{'was' if rest == 1 else 'were'} not cited.").strip()
