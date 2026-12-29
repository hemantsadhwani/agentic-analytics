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
    what = plain_label(run.scope.metric_label).lower()
    flt = "; ".join(f"{f.label} {', '.join(f.values)}" for f in run.scope.filters)
    about = f"{what}{' (' + flt + ')' if flt else ''}"
    if task.terms:
        about += f", and {', '.join(task.terms)}"
    return (f"Which promotions or notes about the data concern {about} between "
            f"{run.periods.a.start} and {run.periods.b.end}?")


def doc_line(c: Any, promos: dict[str, dict[str, Any]], ln: Lines) -> str:
    if c.source == "promotion":
        r = promos[c.entities["DimPromotion.EnglishPromotionName"]]
        ln.name(r["name"])
        return (f"Promotion {r['name']}: {r['type']}, for {r['category']}, "
                f"{ln.pct('disc', 100 * float(r['discount_pct']), signed=False)} discount, "
                f"ran {r['start']} to {r['end']} [{c.id}].")
    return f"Data note: {c.title.split(', ', 1)[-1]} [{c.id}]."


def documents(run: Run, task: Task) -> Result:
    from agentic_reporting.agents.sales_chat.rag import answer_from_documents
    cands, promos = eligible(run, task)
    run.board.step(task, f"{len(cands)} promotions or data notes in the two periods"
                   + (f", naming {', '.join(task.terms)}" if task.terms else ""))
    title = "Promotions and data notes" + (f" for {', '.join(task.terms)}" if task.terms else "")
    rec: dict[str, Any] = {"eligible": [c.id for c in cands]}
    if not cands:
        w = WireFinding(task_id=task.id, agent="documents", title=title, status="nothing",
                        lines=["No promotion or data note was recorded for this scope in the "
                               "two periods."])
        return Result(task.id, "done", found=[Found(wire=w)], record=rec)
    q = doc_question(run, task)
    passages = cands
    if run.docs.index is not None:
        with progress.stage("retrieve"):
            r = run.docs.index.retrieve(q, k=DOC_K, scope=SearchScope(only={c.id for c in cands}))
        run.meter.add_cost(task.id, r.embed_cost_usd)
        passages = [h.chunk for h in r.hits] or cands[:DOC_K]
    else:
        passages = cands[:DOC_K]
    note = ""
    try:
        # only the citations are kept: the lines below are written by code (ADR-0035)
        res = answer_from_documents(q, passages, run.docs.provider, citations_only=True)
        cited = [c["id"] for c in res.citations] if res.found else []
        rec.update(answer_mode=res.answer_mode, model=res.model, problems=res.problems,
                   cited=cited)
        if not res.found and res.problems:          # the model failed, not "nothing found"
            raise RuntimeError("; ".join(res.problems)[:200])
    except Exception as e:  # noqa: BLE001  the documents are listed by code instead
        cited = [c.id for c in passages]
        note = (f"listed by code: the documents model did not answer "
                f"({type(e).__name__}: {str(e)[:120]})")
        rec["error"] = note
    by_id = {c.id: c for c in passages}
    keep = [by_id[i] for i in cited if i in by_id]
    if task.terms:      # a search on the movers' names: a promotion that names one is kept
        have = {c.id for c in keep}
        named = [c for c in cands if c.source == "promotion" and c.id not in have]
        if named:
            keep += named
            rec["named_by_code"] = [c.id for c in named]
    if not keep:
        w = WireFinding(task_id=task.id, agent="documents", title=title, status="nothing",
                        lines=["The promotions and data notes of the two periods say nothing "
                               "about this scope."],
                        queries=[q], note=note)
        return Result(task.id, "done", found=[Found(wire=w)], record=rec)
    ln = Lines(run.scope)
    lines = [doc_line(c, promos, ln) for c in keep]
    rest = len({c.id for c in cands} - {c.id for c in keep})     # eligible, not cited: by code
    if rest:            # in the note, not a line: a line holds only numbers the rows support
        note = (f"{note} {rest} more promotion{'s' if rest != 1 else ''} or data "
                f"note{'s' if rest != 1 else ''} in these periods "
                f"{'was' if rest == 1 else 'were'} not cited.").strip()
    rec["not_cited"] = rest
    w = WireFinding(task_id=task.id, agent="documents", title=title, status="ok",
                    lines=lines,
                    sources=[WireSource(id=c.id, title=c.title) for c in keep],
                    queries=[q], note=note)
    rows = [promos[c.entities["DimPromotion.EnglishPromotionName"]] for c in keep
            if c.source == "promotion"]
    return Result(task.id, "done", found=[Found(wire=w, rows=rows)], record=rec)
