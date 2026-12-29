"""The check of a drafted ticket: code only, no model.

    problems(title, opening, case, choice)      # [] when the draft may be used

Each problem is one plain line. The repair prompt quotes them, so they say what to change.

* **Numbers:** the product's own checker (``core/check.py``). Every number is one the model was given.
* **Dates:** that checker reads the year only. So a day must be a date in the facts, and a month with a
  year must be the month of the case.
* **Side:** a miss below the forecast is never called "over" it, and the other way round.
* **Cause words:** the investigation playbook's list. A ticket says what happened, not why.
* **Code's sentences:** the part of the change and the ask. Code writes both (``facts.py``), so the draft
  may do neither. The number check cannot see a right number in a false sentence.
* **Shape and safety:** the length, one line of title, and the text rules of ``rules.py``.
"""

from __future__ import annotations

import re
from datetime import date

from agentic_reporting.agents.action.facts import ASK, body_of, most_opening_sentences
from agentic_reporting.agents.action.rules import text_problems
from agentic_reporting.agents.investigation import playbook
from agentic_reporting.agents.investigation.checker import cause_problems
from agentic_reporting.core.check import DATE_TOKEN_RE, NATURAL_DATE_RE, RowText, check_section
from agentic_reporting.workflows.tower.records import DRAFT_TITLE_CHARS, Case, TicketChoice, sentence_count
from agentic_reporting.workflows.tower.sighting import Fact, month_words

BODY_CHARS = 600
MONTH_RE = re.compile(r"\b(?:January|February|March|April|May|June|July|August|September|October"
                      r"|November|December)\s+\d{4}\b")
SIDES = {"under_forecast_pct": re.compile(r"(?i)\b(?:over|above)\s+(?:the\s+|its\s+)?forecast\b"),
         "over_forecast_pct": re.compile(r"(?i)\b(?:under|below)\s+(?:the\s+|its\s+)?forecast\b")}
ABOUT_A_PART = re.compile(r"(?i)\b(?:whole change|of the change|split)\b")
AN_ASK = re.compile("|".join([r"\bplease\b", *(re.escape(ask.removeprefix("Please ").rstrip("."))
                                               for ask in ASK.values())]), re.IGNORECASE)


def problems(title: str, opening: str, case: Case, choice: TicketChoice) -> list[str]:
    """Why this draft may not be used, in plain words; an empty list when it may."""
    text = f"{title}\n{opening}"
    words = playbook.load().rules.cause_words
    return [*_shape(title, opening, case, choice), *_numbers(text, case), *_dates(text, case),
            *_side(text, case.facts), *_left_to_code(text, case), *cause_problems(text, words),
            *text_problems(title, opening).values()]


def _shape(title: str, opening: str, case: Case, choice: TicketChoice) -> list[str]:
    found = []
    if not title.strip() or title != title.strip() or len(title.splitlines()) != 1:
        found.append("the title must be one line of text")
    if len(title) > DRAFT_TITLE_CHARS:
        found.append(f"the title has {len(title)} characters; at most {DRAFT_TITLE_CHARS}")
    if not opening.strip():
        return [*found, "the opening is empty"]
    most = most_opening_sentences(case, choice)
    if sentence_count(opening.strip()) > most:
        found.append(f"the opening is too long; at most {most} short sentence{'s' if most > 1 else ''}")
    if len(body_of(case, choice, opening)) > BODY_CHARS:
        found.append(f"the text is too long; at most {BODY_CHARS} characters")
    return found


def _left_to_code(text: str, case: Case) -> list[str]:
    """What the draft says about a part of the change, and what it asks for."""
    part = case.finding.clear_part if case.finding else None
    named = [name for name in (part.part, part.split) if _says(text, name)] if part else []
    found = [f"do not write about '{name}': code adds the part" for name in named
             if not _says(case.title, name)]
    if match := ABOUT_A_PART.search(text):
        found.append(f"do not write '{match.group(0)}': code adds the part")
    if AN_ASK.search(text):
        found.append("do not ask for anything: code adds the ask")
    return found


def _says(text: str, name: str) -> bool:
    """Whether ``name`` stands in the text as whole words."""
    return bool(name) and re.search(rf"(?i)(?<!\w){re.escape(name)}(?!\w)", text) is not None


def _numbers(text: str, case: Case) -> list[str]:
    """Numbers that the model was not given. Names from the data may hold digits ("Road-150")."""
    figures = {f"{fact.name}_{place}": fact.value for place, fact in enumerate(case.facts)}
    names = [case.series, *case.series.split("|")]
    names += [str(fact.value) for fact in case.facts if fact.unit == "text"]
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


def _dates(text: str, case: Case) -> list[str]:
    """Days that are in no fact, and months that are not the month of the case."""
    days = [match.group(0) for match in (*NATURAL_DATE_RE.finditer(text), *DATE_TOKEN_RE.finditer(text))]
    without_days = text
    for day in days:
        without_days = without_days.replace(day, " ")
    known = _known_dates(case.facts) | {case.month, month_words(case.month)}
    wrong = [words for words in [*days, *MONTH_RE.findall(without_days)] if words not in known]
    return [f"the date {words} is not one of the facts" for words in dict.fromkeys(wrong)]


def _side(text: str, facts: list[Fact]) -> list[str]:
    names = {fact.name for fact in facts}
    return [f"'{match.group(0)}' is the wrong side of the forecast"
            for name, wrong in SIDES.items() if name in names and (match := wrong.search(text))]
