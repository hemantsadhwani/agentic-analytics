"""The sentence a model writes over several rows: checked by code, one repair, else a template."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.agents.report.draft import user_message as draft_message
from agentic_reporting.agents.sales_chat.chat.answer import ChatAnswer
from agentic_reporting.agents.sales_chat.chat.code_sentences import (
    _filter_values,
    compare_line,
    group_answer,
    series_answer,
    template_answer,
    with_separators,
)
from agentic_reporting.agents.sales_chat.chat.request import Asked
from agentic_reporting.agents.sales_chat.period_check import PeriodComparison, period_problems
from agentic_reporting.agents.sales_chat.timeframe import (
    TimeRange,
)
from agentic_reporting.core import progress, prompts, tracing
from agentic_reporting.core.check import RowText, check_section, row_labels
from agentic_reporting.core.prompt_guard import drop_sentences, unanchored
from agentic_reporting.core.providers.base import ProviderUnavailable
from agentic_reporting.data.query import QueryResult
from agentic_reporting.data.schema_graph import (
    LinkResult,
)

ANSWER_MAX_TOKENS = 400
ANSWER_MAX_WORDS = 60
ANSWER_PROMPT = prompts.load("sales_chat", "answer")


@dataclass(frozen=True)
class Periods:
    """The period a multi-row answer is about (None: no dates) and, for a comparison, the
    earlier period."""
    asked: TimeRange | None = None
    earlier: TimeRange | None = None


@dataclass(frozen=True)
class _Prose:
    """What the model is given for a multi-row answer, and what its sentence is checked against:
    the section and query it reads, the result's facts, each row's text cells, the names from
    the data, and the years it may write."""
    section: dict[str, Any]
    query: dict[str, Any]
    facts: dict[str, Any]
    row_text: RowText
    years: list[int]


def _model_prompt(question: str, lr: LinkResult, periods: Periods) -> str:
    """The instruction for the answer: the question, the time grouping, the two periods."""
    prompt = f"Answer this question: {question}"
    if lr.time_grain:
        unit = lr.time_grain["unit"]
        prompt += (f" Each row is one calendar {unit} (column {lr.time_grain['alias']}); name "
                   f"the {unit} of every number you write.")
    if periods.earlier and periods.asked:
        name = lr.metrics[0]
        prompt += (f" Column {name} is {periods.asked.label}; {name}_earlier is "
                   f"{periods.earlier.label}; any change columns were computed by code from those two.")
    return prompt


def _text_cells(rows: list[list[Any]]) -> list[str]:
    """Every text cell of the rows, row by row."""
    cells = []
    for row in rows:
        cells += [v for v in row if isinstance(v, str)]
    return cells


def _range_years(ranges: list[TimeRange]) -> set[int]:
    """The years the ranges start and end in."""
    years = set()
    for r in ranges:
        years |= {int(r.start[:4]), int(r.end[:4])}
    return years


def _prose_inputs(question: str, lr: LinkResult, result: QueryResult, periods: Periods) -> _Prose:
    """The model's section and query, and what its sentence is checked against."""
    section = {"heading": "Answer", "max_words": ANSWER_MAX_WORDS,
               "prompt": _model_prompt(question, lr, periods)}
    query = {"columns": result.columns, "rows": result.rows, "facts": result.facts,
             "truncated": result.truncated}
    names = _text_cells(result.rows) + _filter_values(lr.filters)
    spans = [r for r in (periods.asked, periods.earlier) if r]
    years = sorted(set(result.dates_ok) | _range_years(spans))
    return _Prose(section, query, result.facts, RowText(row_labels(result.columns, result.rows), names),
                  years)


def _draft(ans: ChatAnswer, provider: Any, prose: _Prose, problems: list[str] | None,
           previous: str | None) -> SectionDraft | None:
    """One model call for the sentence (a repair turn when ``problems``); its tokens and cost
    are added to ``ans``. None when the call fails or returns no draft."""
    try:
        with progress.stage("write_answer"), tracing.using(ANSWER_PROMPT):
            resp = provider.complete(system=ANSWER_PROMPT.text, max_tokens=ANSWER_MAX_TOKENS,
                                     schema=SectionDraft, messages=[{"role": "user", "content":
                                     draft_message(prose.section, prose.query, problems, previous)}])
    except (ValueError, ProviderUnavailable):
        return None
    ans.input_tokens += resp.input_tokens
    ans.output_tokens += resp.output_tokens
    ans.cost_usd += resp.cost_usd
    return resp.parsed if isinstance(resp.parsed, SectionDraft) else None


def _use_draft(ans: ChatAnswer, draft: SectionDraft, prose: _Prose, used: list[dict[str, Any]]) -> None:
    """A checked draft becomes the answer, with thousands separators. Writes nothing when no
    sentence is left once the loose ones are dropped."""
    # A sentence with no number and no name from the rows is about nothing the query
    # returned, so nothing can check it: code drops it (prompt_guard; ADR-0034).
    names = prose.row_text.names or []
    loose = unanchored(draft.text, names)
    if loose:
        ans.check["dropped_sentences"] = loose
        draft.text = drop_sentences(draft.text, loose)
        if not draft.text.strip():
            return
    text = with_separators(draft.text, prose.years, names)
    if text != draft.text and not check_section(text, prose.facts, prose.years, used,
                                                prose.row_text).ok:
        text = draft.text                 # never trade a checked sentence for a format
    ans.text, ans.answer_mode = text, "model"


def _review_draft(ans: ChatAnswer, draft: SectionDraft, prose: _Prose,
                  comparison: PeriodComparison | None) -> list[str] | None:
    """Check the draft and keep the result on ``ans``. Returns the problems for a repair turn;
    None when there is nothing to repair (the draft is the answer, or nothing of it is left)."""
    used = [n.model_dump() for n in draft.numbers_used]
    with progress.stage("check"):
        chk = check_section(draft.text, prose.facts, prose.years, used, prose.row_text)
    ans.check = chk.to_dict()
    # Two periods: each value must be said for its own period (period_check; ADR-0034).
    wrong_period = (period_problems(draft.text, prose.facts, comparison,
                                    [u["fact_key"] for u in used], prose.row_text.names)
                    if chk.ok and comparison else [])
    if wrong_period:
        ans.check["ok"], ans.check["wrong_period"] = False, wrong_period
        return wrong_period
    if not chk.ok:
        return chk.problems()
    _use_draft(ans, draft, prose, used)
    return None


def _template_rows(ans: ChatAnswer, lr: LinkResult, result: QueryResult, earlier: TimeRange | None) -> None:
    """The fallback: one metric over time in one line, else one code-written line per row
    (the first ten)."""
    with progress.stage("write_answer"):
        one = series_answer(lr, result)
        if one:
            ans.text, ans.answer_mode = one, "template"
            return
        label = lr.metric_definitions[lr.metrics[0]]["label"]
        lines = [compare_line(lr.metrics[0], label, result.columns, r) if earlier
                 else template_answer(label, result.columns, r) for r in result.rows[:10]]
        more = (f" (and {len(result.rows) - 10} more rows in the table)"
                if len(result.rows) > 10 else "")
        ans.text = " ".join(lines) + more
        ans.answer_mode = "template"


def _model_answer(ans: ChatAnswer, asked: Asked, result: QueryResult, provider: Any,
                  periods: Periods) -> None:
    """Prose over a multi-row result, checked; one repair; else the template per row.
    One metric over time is written by code at once (series_answer): the model's sentence for a
    series failed the number check on most runs, so it cost two calls and ~15 s for the same
    template answer (backlog, 9 Dec 2026). One metric over many groups is written by code too
    (group_answer): the model listed every group with every decimal."""
    lr = asked.link
    one = series_answer(lr, result) or group_answer(lr, result, asked.question)
    if one:
        with progress.stage("write_answer"):
            ans.text, ans.answer_mode = one, "template"
        return
    prose = _prose_inputs(asked.question, lr, result, periods)
    comparison = None
    if periods.earlier and periods.asked:
        comparison = PeriodComparison(lr.metrics[0], periods.asked, periods.earlier, prose.years)
    problems: list[str] | None = None
    previous = None
    for _ in range(2):
        draft = _draft(ans, provider, prose, problems, previous)
        if draft is None:
            break
        problems = _review_draft(ans, draft, prose, comparison)
        if problems is None:
            break
        previous = draft.text
    if ans.answer_mode != "model":
        _template_rows(ans, lr, result, periods.earlier)
