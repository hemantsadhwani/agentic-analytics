"""Step 6 for any other table: the model writes one or two sentences, and code checks them."""

from __future__ import annotations

from typing import Any

from agentic_reporting.agents.report.draft import SectionDraft
from agentic_reporting.agents.report.draft import user_message as draft_message
from agentic_reporting.agents.report.skill_checks import has_word
from agentic_reporting.agents.sales_chat.chat import ChatAnswer
from agentic_reporting.agents.sales_chat.forecast_chat.sentences import row_sentence
from agentic_reporting.core import progress, prompts, tracing
from agentic_reporting.core.check import RowText, check_section, row_labels
from agentic_reporting.core.providers.base import ProviderUnavailable
from agentic_reporting.data.query import QueryResult

ANSWER_PROMPT = prompts.load("sales_chat", "forecast_answer")


HEDGE_ANY = ("forecast", "expected", "projected")
HEDGE_NONE = ("will",)
ANSWER_MAX_WORDS = 60
ANSWER_MAX_TOKENS = 500


def hedge_problems(text: str, columns: list[str]) -> list[str]:
    """Numbers about the future (a ``p50`` column) must sound like a forecast, never a fact."""
    if "p50" not in columns:
        return []
    out = [] if any(has_word(text, w) for w in HEDGE_ANY) else [
        "this is a forecast; use one of the words " + ", ".join(f"'{w}'" for w in HEDGE_ANY)]
    return out + [f"this is a forecast; do not use the word '{w}'"
                  for w in HEDGE_NONE if has_word(text, w)]


def write_answer(ans: ChatAnswer, result: QueryResult, provider: Any,
                 resolved: dict[str, Any]) -> None:
    """The model writes one or two sentences; numbers and hedge checked; one repair; else
    one template line per row (first ten)."""
    section = {"heading": "Answer", "max_words": ANSWER_MAX_WORDS,
               "prompt": f"Answer this question from the forecast table: {ans.question}"}
    query = {"columns": result.columns, "rows": result.rows, "facts": result.facts,
             "truncated": result.truncated}
    # Names come from the data and the tool's contract, never from the model: text cells,
    # the resolved values, and column names (coverage_80_pct holds a digit that is no claim).
    names = [v for r in result.rows for v in r if isinstance(v, str)] + [
        v for k, v in resolved.items() if k in ("category", "territory", "series_id")]
    names += [form for c in result.columns for form in (c, c.replace("_", " "))]
    problems: list[str] | None = None
    previous = None
    for _ in range(2):
        try:
            with progress.stage("write_answer"), tracing.using(ANSWER_PROMPT):
                resp = provider.complete(system=ANSWER_PROMPT.text, max_tokens=ANSWER_MAX_TOKENS,
                                         schema=SectionDraft, messages=[{"role": "user", "content":
                                         draft_message(section, query, problems, previous)}])
        except (ValueError, ProviderUnavailable):
            break
        ans.input_tokens += resp.input_tokens
        ans.output_tokens += resp.output_tokens
        ans.cost_usd += resp.cost_usd
        d = resp.parsed if isinstance(resp.parsed, SectionDraft) else None
        if d is None:
            break
        with progress.stage("check"):
            chk = check_section(d.text, result.facts, result.dates_ok,
                                [n.model_dump() for n in d.numbers_used],
                                RowText(row_labels(result.columns, result.rows), names))
            problems = chk.problems() + hedge_problems(d.text, result.columns)
        ans.check = chk.to_dict()
        if not problems:
            ans.text, ans.answer_mode = d.text, "model"
            return
        previous = d.text
    with progress.stage("write_answer"):
        lines = [row_sentence(result.columns, r) for r in result.rows[:10]]
        more = (f" (and {len(result.rows) - 10} more rows in the table)"
                if len(result.rows) > 10 else "")
        ans.text, ans.answer_mode = " ".join(lines) + more, "template"
