"""The check of a drafted ticket: code only, no model.

    problems(title, body, case, facts)          # [] when the draft may be used

Each problem is one plain line. The repair prompt quotes them, so they say what to change.

* **Numbers:** the product's own checker (``core/check.py``). Every number is one of the facts.
* **Dates:** that checker reads the year only. So a day must be a date in the facts, and a month with a
  year must be the month of the case.
* **Side:** a miss below the forecast is never called "over" it, and the other way round.
* **Cause words:** the investigation playbook's list. A ticket says what happened, not why.
* **Shape and safety:** the length, one line of title, and the text rules of ``rules.py``.
"""

from __future__ import annotations

import re
from datetime import date

from agentic_reporting.agents.action.facts import month_words
from agentic_reporting.agents.action.rules import text_problems
from agentic_reporting.agents.investigation import playbook
from agentic_reporting.agents.investigation.checker import cause_problems
from agentic_reporting.core.check import DATE_TOKEN_RE, NATURAL_DATE_RE, RowText, check_section
from agentic_reporting.workflows.tower.records import DRAFT_TITLE_CHARS, MAX_SENTENCES, Case, sentence_count
from agentic_reporting.workflows.tower.sighting import Fact

BODY_CHARS = 600
MONTH_RE = re.compile(r"\b(?:January|February|March|April|May|June|July|August|September|October"
                      r"|November|December)\s+\d{4}\b")
SIDES = {"under_forecast_pct": re.compile(r"(?i)\b(?:over|above)\s+(?:the\s+|its\s+)?forecast\b"),
         "over_forecast_pct": re.compile(r"(?i)\b(?:under|below)\s+(?:the\s+|its\s+)?forecast\b")}


def problems(title: str, body: str, case: Case, facts: list[Fact]) -> list[str]:
    """Why this draft may not be used, in plain words; an empty list when it may."""
    text = f"{title}\n{body}"
    words = playbook.load().rules.cause_words
    return [*_shape(title, body), *_numbers(text, case, facts), *_dates(text, case, facts),
            *_side(text, facts), *cause_problems(text, words), *text_problems(title, body).values()]


def _shape(title: str, body: str) -> list[str]:
    found = []
    if not title.strip() or title != title.strip() or len(title.splitlines()) != 1:
        found.append("the title must be one line of text")
    if len(title) > DRAFT_TITLE_CHARS:
        found.append(f"the title has {len(title)} characters; at most {DRAFT_TITLE_CHARS}")
    if not body.strip():
        found.append("the text is empty")
    if sentence_count(body.strip()) > MAX_SENTENCES or len(body) > BODY_CHARS:
        found.append(f"the text is too long; at most {MAX_SENTENCES} sentences and {BODY_CHARS} characters")
    return found


def _numbers(text: str, case: Case, facts: list[Fact]) -> list[str]:
    """Numbers that are no fact. Names from the data may hold digits ("Road-150")."""
    figures = {f"{fact.name}_{place}": fact.value for place, fact in enumerate(facts)}
    names = [case.series, *case.series.split("|")]
    names += [str(fact.value) for fact in facts if fact.unit == "text"]
    if case.finding and case.finding.clear_part:
        names.append(case.finding.clear_part.part)
    result = check_section(text, figures, dates_ok=[int(case.month[:4])], row_text=RowText(names=names))
    return [f"the number {token} is not one of the facts" for token in result.unsupported]


def _known_dates(facts: list[Fact]) -> set[str]:
    """The dates in the facts, in the ways a ticket may write them."""
    known: set[str] = set()
    for fact in facts:
        try:
            day = date.fromisoformat(str(fact.value))
        except ValueError:
            continue
        month, _, year = month_words(day.isoformat()[:7]).partition(" ")
        known |= {day.isoformat(), f"{day.day} {month} {year}", f"{month} {day.day}, {year}"}
    return known


def _dates(text: str, case: Case, facts: list[Fact]) -> list[str]:
    """Days that are in no fact, and months that are not the month of the case."""
    days = [match.group(0) for match in (*NATURAL_DATE_RE.finditer(text), *DATE_TOKEN_RE.finditer(text))]
    without_days = text
    for day in days:
        without_days = without_days.replace(day, " ")
    known = _known_dates(facts) | {case.month, month_words(case.month)}
    wrong = [words for words in [*days, *MONTH_RE.findall(without_days)] if words not in known]
    return [f"the date {words} is not one of the facts" for words in dict.fromkeys(wrong)]


def _side(text: str, facts: list[Fact]) -> list[str]:
    names = {fact.name for fact in facts}
    return [f"'{match.group(0)}' is the wrong side of the forecast"
            for name, wrong in SIDES.items() if name in names and (match := wrong.search(text))]
