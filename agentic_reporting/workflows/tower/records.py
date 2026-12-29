"""One case of the Sales Control Tower: what is stored about it, and how it may move (ADR-0053).

    case = open_case(RangeMiss(...), trace_id=..., release=..., opened_at=now)   # code, no model
    case = case.changed(status="investigate")                                    # one legal move
    choice = choose_ticket(case.kind, finding, verdict)                          # which ticket, or None

It moves  open > investigate > review > propose > rules > wait_for_person > act > close.
``review`` only happens for a case outside the forecast range. From every step a case may also
close early, and ``closed_as`` says why. Only a person's yes leads to ``act``.

A live case belongs to ``org``, like a report run. A case from a replay of sample data belongs to
whoever pressed the button, and nobody else sees it, decides it or replaces it.

Every record is checked when it is made, and ``Case.changed`` checks the whole case again. Pydantic's
own ``model_copy`` does not, so do not use it to change a case. This folder's records import nothing
from the rest of the package: ``EditReason``, ``Verdict`` and ``ORG`` are copies, and a test compares
them with their source.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, Field, model_validator

from agentic_reporting.workflows.tower.sighting import (
    CaseKind,
    Fact,
    Month,
    Record,
    Sighting,
    facts_of,
    title_of,
)

Step = Literal["open", "investigate", "review", "propose", "rules", "wait_for_person", "act", "close"]
ClosedAs = Literal["ticket_opened", "no_action", "refused_by_rules", "rejected", "dismissed",
                   "not_decided", "stopped_by_limit", "failed"]
Verdict = Literal["keep", "watch", "re_evaluate"]                   # the demand agent's (its contract)
EditReason = Literal["wrong_fact", "wrong_emphasis", "wording", "hedging", "too_long", "missing_point"]
TicketKind = Literal["data_gap", "model_review", "sales_change"]
RuleName = Literal["allowed_kind", "allowed_owner", "one_ticket_per_case", "daily_cap",
                   "no_personal_data", "safe_text"]
Backend = Literal["builtin", "jira"]
TicketStatus = Literal["open", "closed"]
Outcome = Literal["cause_confirmed", "not_the_cause", "no_action_needed"]

ORG = "org"                             # the owner of what the whole organisation shares
VISITOR = "u:visitor-"                  # the owner of one visitor's session starts with this
TOWER = "system:tower"                  # who asks for a review: the tower, not a person
DATA_TEAM, DEMAND_PLANNING = "data-team", "demand-planning"
SALES_MANAGER, ALL_REGIONS = "sales-manager", "all-regions"
DAYS_TO_DECIDE = 30                     # then an undecided case closes as ``not_decided``
REPLAY_DAYS = 7                         # the same for a replay case, which is deleted then
MAX_SENTENCES = 3
TITLE_CHARS = 120                       # of a ticket as it is sent
DRAFT_TITLE_CHARS = 110                 # of a ticket as it is written: "[Replay] " must still fit

PATHS: dict[CaseKind, tuple[Step, ...]] = {
    "outside_range": ("open", "investigate", "review", "propose", "rules", "wait_for_person", "act",
                      "close"),
    "data_gap": ("open", "investigate", "propose", "rules", "wait_for_person", "act", "close")}


def is_legal_move(kind: CaseKind, now: Step, then: Step) -> bool:
    """Whether a case of this kind may go from ``now`` to ``then``: the next step, or an early close."""
    path = PATHS[kind]
    if now == "close" or now not in path:
        return False
    return then in ("close", path[path.index(now) + 1])


def sentence_count(text: str) -> int:
    """How many sentences ``text`` has, the last one also without its full stop."""
    ends = len(re.findall(r"[.!?](?=\s|$)", text))
    return ends if text.endswith((".", "!", "?")) else ends + 1


def _short_enough(text: str) -> str:
    if sentence_count(text.strip()) > MAX_SENTENCES:
        raise ValueError(f"at most {MAX_SENTENCES} sentences")
    return text


ONE_LINE = r"^\S[^\r\n]*$"
CaseId = Annotated[str, Field(pattern=r"^C-[0-9a-f]{10}$")]
ReplayRun = Annotated[str, Field(pattern=r"^r-[A-Za-z0-9-]{1,40}$")]
Person = Annotated[str, Field(pattern=r"^u:[A-Za-z0-9][A-Za-z0-9._@+-]{0,127}$")]
TicketOwner = Annotated[str, Field(pattern=r"^[a-z]+(-[a-z]+)*(/[a-z]+(-[a-z]+)*)?$", max_length=80)]
DraftTitle = Annotated[str, Field(pattern=ONE_LINE, max_length=DRAFT_TITLE_CHARS)]
TicketTitle = Annotated[str, Field(pattern=ONE_LINE, max_length=TITLE_CHARS)]
TicketBody = Annotated[str, Field(pattern=r"\S", max_length=600, description="At most three sentences."),
                       AfterValidator(_short_enough)]
TicketId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
TicketNote = Annotated[str, Field(max_length=200)]
TicketUrl = Annotated[str, Field(pattern=r"^(https://|/)[^\s/]\S*$", max_length=500)]


# --- the parts of a case ----------------------------------------------------------------------------

class Replay(Record):
    """One press of the replay button: its run id, and who pressed it (a person, or the session of a
    visitor who is not signed in: ``u:visitor-<session>``)."""
    run: ReplayRun
    owner: Person


class ClearPart(Record):
    """The one part that holds most of the change: "Reseller", of the split "channel"."""
    split: str
    part: str
    share_pct: float


class Finding(Record):
    """What the investigation found: its checked sentences, and the facts a ticket may quote.
    ``region`` is the sales region the change is about, or empty for more than one."""
    sentences: list[str] = Field(min_length=1)
    facts: list[Fact] = Field(default_factory=list)
    clear_part: ClearPart | None = None
    region: str = ""


class Review(Record):
    """The demand agent's answer about the forecast (ADR-0036), asked for by the tower."""
    review_id: str = Field(min_length=1, max_length=64)
    verdict: Verdict
    asked_by: Literal["system:tower"] = TOWER
    facts: list[Fact] = Field(default_factory=list)


class TicketChoice(Record):
    """Which ticket fits a case, and who gets it."""
    kind: TicketKind
    owner: TicketOwner


class ProposedAction(TicketChoice):
    """The ticket as drafted. Every number in the title and the body must be one of ``facts``.

    ``model`` and ``prompt_hash`` say what made the draft. ``draft_refused`` is for the page: plain words
    that say why the model's draft was not used and that code wrote the text. Empty: it was used."""
    title: DraftTitle
    body: TicketBody
    facts: list[Fact] = Field(default_factory=list)
    model: str = Field(default="", max_length=120)
    prompt_hash: str = Field(default="", pattern=r"^([0-9a-f]{8,64})?$")
    draft_refused: str = Field(default="", max_length=300)


class RuleResult(Record):
    """One rule that code checked before a person is asked: passed, or the reason it was not."""
    rule: RuleName
    passed: bool
    reason: str = ""

    @model_validator(mode="after")
    def _says_why(self) -> RuleResult:
        if self.passed == bool(self.reason):
            raise ValueError("a broken rule gives its reason, a passed one gives none")
        return self


class Decision(Record):
    """What an approver decided about the proposed ticket. An edit is a yes with other words."""
    decision: Literal["approve", "reject", "edit"]
    reason: EditReason | None = None
    by: Person
    at: AwareDatetime
    edited_title: DraftTitle | None = None
    edited_body: TicketBody | None = None

    @model_validator(mode="after")
    def _is_clear(self) -> Decision:
        edited = bool(self.edited_title or self.edited_body)
        if self.by.startswith(VISITOR):
            raise ValueError("a visitor decides nothing")
        if edited != (self.decision == "edit"):
            raise ValueError("an edit, and only an edit, brings the new text")
        if self.decision == "edit" and self.reason is None:
            raise ValueError("an edit needs a reason code")
        if self.decision == "approve" and self.reason is not None:
            raise ValueError("an approval has no reason code")
        return self


class Ticket(Record):
    """The ticket that was opened, and where to see it. ``note`` is one plain sentence for the page when
    the ticket is not where a person would look for it: Jira's daily limit was reached."""
    id: TicketId
    backend: Backend
    url: TicketUrl
    status: TicketStatus = "open"
    note: TicketNote = ""


# --- the case ---------------------------------------------------------------------------------------

class Case(Record):
    """One series (or sales source) and one month that needs a look, from the watcher to the outcome."""
    id: CaseId
    owner: Literal["org"] | Person = ORG
    kind: CaseKind
    series: str
    month: Month
    status: Step = "open"
    closed_as: ClosedAs | None = None
    title: str
    facts: list[Fact] = Field(default_factory=list)          # what the watcher saw
    finding: Finding | None = None
    review: Review | None = None
    action: ProposedAction | None = None
    rules: list[RuleResult] = Field(default_factory=list)
    decision: Decision | None = None
    ticket: Ticket | None = None
    outcome: Outcome | None = None                           # may arrive after the case is closed
    trace_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")  # as the demand agent's contract has it
    release: str = Field(min_length=1, max_length=64)
    replay_run: ReplayRun | Literal[""] = ""                 # empty: a live case
    opened_at: AwareDatetime
    closes_at: AwareDatetime

    @property
    def replay(self) -> bool:
        """True for a case that a replay of sample data opened."""
        return bool(self.replay_run)

    @property
    def said_yes(self) -> bool:
        """True when an approver said yes to the ticket, as drafted or with an edit."""
        return self.decision is not None and self.decision.decision != "reject"

    @property
    def yes_kept(self) -> bool:
        """True after a person's yes while no ticket is open yet: opening the ticket closes the case."""
        return self.said_yes and self.status != "close"

    @model_validator(mode="after")
    def _agrees_with_itself(self) -> Case:
        for problem, found in {**self._owner_problems(), **self._ending_problems()}.items():
            if found:
                raise ValueError(problem)
        return self

    def _owner_problems(self) -> dict[str, bool]:
        """What can be wrong between a case, its kind and its owner, and whether it is."""
        decided_by_another = self.decision is not None and self.decision.by != self.owner
        return {
            "a live case belongs to the organisation, a replay to who started it":
                self.replay != (self.owner != ORG),
            "only the owner of a replay case decides it": self.replay and decided_by_another,
            "only a case outside the range has a review":
                self.kind == "data_gap" and (self.review is not None or self.status == "review"),
            f"a case closes {DAYS_TO_DECIDE} days after it opened, a replay after {REPLAY_DAYS}":
                self.closes_at != closing_time(self.opened_at, replay=self.replay)}

    def _ending_problems(self) -> dict[str, bool]:
        """What can be wrong with a decision, a ticket and a closed case, and whether it is."""
        rejected = self.decision is not None and self.decision.decision == "reject"
        return {
            "acting, and a ticket, needs a person's yes":
                (self.status == "act" or self.ticket is not None) and not self.said_yes,
            "an outcome needs a ticket": self.outcome is not None and self.ticket is None,
            "a closed case, and only a closed one, says how it closed":
                (self.status == "close") != (self.closed_as is not None),
            "closed_as ticket_opened needs a ticket, and a ticket closes a case only that way":
                self.status == "close" and (self.closed_as == "ticket_opened") != (self.ticket is not None),
            "closed_as rejected needs a person's no": self.closed_as == "rejected" and not rejected,
            "closed_as not_decided means nobody decided":
                self.closed_as == "not_decided" and self.decision is not None}

    def changed(self, **changes: Any) -> Case:
        """A copy with ``changes``, checked as a whole. ``ValueError`` for an illegal move."""
        then = changes.get("status", self.status)
        if then != self.status and not is_legal_move(self.kind, self.status, then):
            raise ValueError(f"a {self.kind} case cannot move from {self.status} to {then}")
        return Case.model_validate({**self.model_dump(), **changes})

    def body(self) -> dict[str, Any]:
        """As stored: plain JSON values."""
        return self.model_dump(mode="json")


# --- opening a case: code only ----------------------------------------------------------------------

def closing_time(opened_at: datetime, *, replay: bool = False) -> datetime:
    """When a case that nobody decided closes by itself."""
    return opened_at + timedelta(days=REPLAY_DAYS if replay else DAYS_TO_DECIDE)


def dedupe_key(series: str, month: str, replay_run: str = "") -> str:
    """What makes a case the only one of its kind: its series and month, and for a replay also its run."""
    return "/".join((replay_run or "live", series, month))


def case_id(key: str) -> str:
    """The id for a ``dedupe_key``. The same key gives the same id, so a create-only write of the case
    keeps the first one."""
    return f"C-{hashlib.sha256(key.encode()).hexdigest()[:10]}"


def open_case(sighting: Sighting, *, trace_id: str, release: str, opened_at: datetime,
              replay: Replay | None = None) -> Case:
    """A new case for what the watcher saw: a live one, or one of a replay of sample data."""
    run, owner = (replay.run, replay.owner) if replay else ("", ORG)
    return Case(id=case_id(dedupe_key(sighting.series, sighting.month, run)), owner=owner,
                kind=sighting.kind, series=sighting.series, month=sighting.month,
                title=title_of(sighting), facts=facts_of(sighting), trace_id=trace_id, release=release,
                replay_run=run, opened_at=opened_at,
                closes_at=closing_time(opened_at, replay=replay is not None))


def replaced_by(waiting: Case, others: Iterable[Case]) -> list[Case]:
    """The older cases to close as ``not_decided`` now that ``waiting`` waits for a person: the same
    owner's undecided ones from earlier replay runs. None for a live case, or before it waits."""
    if not waiting.replay or waiting.status != "wait_for_person":
        return []
    return [case for case in others if _is_replaced(case, waiting)]


def _is_replaced(case: Case, waiting: Case) -> bool:
    undecided = case.status != "close" and case.decision is None
    earlier_run = case.replay and case.replay_run != waiting.replay_run
    return (undecided and earlier_run and case.owner == waiting.owner
            and case.opened_at < waiting.opened_at)


# --- which ticket: code only ---------------------------------------------------------------------------

def sales_manager_of(region: str) -> str:
    """The ticket owner for a sales region: ``sales-manager/united-kingdom``."""
    place = re.sub(r"[^a-z]+", "-", region.lower()).strip("-")
    return f"{SALES_MANAGER}/{place or ALL_REGIONS}"


def choose_ticket(kind: CaseKind, finding: Finding, verdict: Verdict | None) -> TicketChoice | None:
    """Which ticket a case leads to, first match wins; None means no action.
    ``verdict`` is None when there was no review."""
    if kind == "data_gap":
        return TicketChoice(kind="data_gap", owner=DATA_TEAM)
    if verdict == "re_evaluate":
        return TicketChoice(kind="model_review", owner=DEMAND_PLANNING)
    if finding.clear_part is not None:
        return TicketChoice(kind="sales_change", owner=sales_manager_of(finding.region))
    return None
