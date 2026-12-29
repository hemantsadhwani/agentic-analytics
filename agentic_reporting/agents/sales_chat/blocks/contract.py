"""The contract with the web page: one class per block type, and ``AnswerState`` around them.

``python -m agentic_reporting.agents.sales_chat.blocks --schema`` prints it as JSON Schema, and the
web types are generated from that. A class docstring is part of the schema, so adding or changing
one here changes a file under ``web/`` too.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

BLOCKS_VERSION = 1
MAX_BARS = 12            # more rows than this stay in the table; the chart shows the first 12
MAX_SERIES = 6           # a split by a second column draws at most this many series
MAX_SHARE = 6            # a share ring shows the top items; the rest fold into "Other"
BASIS = "Computed by code from the rows below"

Number = float | int


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Summary(_Block):
    """The answer in words, who wrote them, and the check on exactly these words (8 Dec 2026).

    * ``written_by``: ``model`` (the model's sentence, which passed the checks), ``code`` (a
      template over the rows: one row, a forecast over several months, or the fallback after
      the model's sentence failed), ``quote`` (a document passage quoted as written, after the
      model's answer failed). None: the answer does not say (an older body).
    * ``checked``: the number checker's verdict on ``text``, the words shown, and nothing else.
      True only for a model sentence that passed. None when code wrote or quoted the words (the
      checker did not read them; template numbers are copied from the rows) and when the route
      has no check. False only for an older body that says nothing of who wrote the words and
      whose shown text failed; this service never shows a failed sentence.
    * ``model_text_rejected``: the model wrote a sentence, it failed the number check or the
      hedge rule after its repair, and code or a quote replaced it. That failed verdict is in
      ``Working.check``, about the sentence that was not used."""
    type: Literal["summary"] = "summary"
    text: str
    checked: bool | None = None
    written_by: Literal["model", "code", "quote"] | None = None
    model_text_rejected: bool = False


class Tile(_Block):
    """One number, and its change against the earlier period when the question compared."""
    type: Literal["tile"] = "tile"
    label: str
    value: Number | str
    measure: str | None = None       # the governed metric's label, e.g. "Total sales (USD)"
    earlier: Number | None = None
    change: Number | None = None
    change_pct: Number | None = None
    note: str | None = None          # e.g. the period: "2013-01-01 to 2013-11-29"


class Series(_Block):
    name: str
    values: list[Number | None]


class Bars(_Block):
    """One category, one measure; a second series when two periods are compared."""
    type: Literal["bars"] = "bars"
    title: str
    category: str                    # what the bars are, e.g. "Product"
    labels: list[str]
    series: list[Series] = Field(min_length=1, max_length=MAX_SERIES)
    change_pct: list[Number | None] | None = None
    measure: str | None = None
    more: int = 0                    # rows beyond MAX_BARS, shown in the table only


class Line(_Block):
    """A measure over time."""
    type: Literal["line"] = "line"
    title: str
    x_label: str
    x: list[str]
    series: list[Series] = Field(min_length=1)
    measure: str | None = None
    partial_periods: list[str] = Field(default_factory=list)  # x values ending after the data
    data_to: str | None = None                       # the data's last date, when any is partial


class Band(_Block):
    """A forecast with its interval, and the actuals where the tool returned them."""
    type: Literal["band"] = "band"
    title: str
    x_label: str
    x: list[str]
    value: list[Number | None]
    low: list[Number | None]
    high: list[Number | None]
    actual: list[Number | None] | None = None
    measure: str | None = None
    interval: str | None = None      # e.g. "80% interval", from the tool's own metadata


class Kpi(_Block):
    label: str
    value: Number | str
    note: str | None = None
    change_pct: Number | None = None


class Kpis(_Block):
    """The headline figures above a chart: total, top item, its share, latest period and its
    change. Code's arithmetic on the returned rows (see the module docstring)."""
    type: Literal["kpis"] = "kpis"
    items: list[Kpi] = Field(min_length=1, max_length=4)
    measure: str | None = None
    basis: str = BASIS


class Share(_Block):
    """Each item's part of the total, for one additive measure over 2+ items, all positive."""
    type: Literal["share"] = "share"
    title: str
    labels: list[str]
    values: list[Number]
    pct: list[Number]                # rounded to one decimal by code
    total: Number
    measure: str | None = None
    basis: str = BASIS


class NameGroup(_Block):
    label: str | None = None
    items: list[str]


class Names(_Block):
    """A list of names (a graph answer has no numbers), in groups when the rows carry a
    parent first: provinces under their country. Drawn as chips, never computed."""
    type: Literal["names"] = "names"
    title: str
    item_label: str
    group_label: str | None = None
    groups: list[NameGroup] = Field(min_length=1)


class Table(_Block):
    """The rows as returned. Every chart has this twin."""
    type: Literal["table"] = "table"
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False


class Source(_Block):
    id: str
    title: str


class Sources(_Block):
    """The documents an answer cites."""
    type: Literal["sources"] = "sources"
    items: list[Source]


class UnderstoodLine(_Block):
    words: str
    meaning: str
    detail: str = ""
    source: str = ""


class Check(_Block):
    """The number checker's verdict on the model's last sentence. ``used``: True when that
    sentence is the answer shown; False when it failed (the number check, or the forecast
    route's hedge rule) and code or a quote replaced it; None when the answer does not say."""
    ok: bool
    numbers_checked: int = 0
    unsupported: list[str] = []
    used: bool | None = None


class Working(_Block):
    """Show the work: how the question was read, what ran, what the checker found."""
    type: Literal["working"] = "working"
    route: str
    understood: list[UnderstoodLine] = []
    assumptions: list[str] = []
    queries: list[str] = []          # SQL or Cypher, in the order they ran
    tables: list[str] = []
    tool: dict[str, Any] | None = None          # a forecast tool pick: name, arguments, problems
    check: Check | None = None
    data_as_of: str | None = None
    model: str | None = None
    cost_usd: Number | None = None
    latency_ms: Number | None = None


class Choice(_Block):
    label: str
    question: str | None = None      # ask this instead
    metric: str | None = None        # or answer the clarifying question with this metric


class Question(_Block):
    """A clarifying question, or other ways to ask after a refusal."""
    type: Literal["question"] = "question"
    text: str
    choices: list[Choice] = []


class Notice(_Block):
    """No answer: refused, unavailable, over budget. Said plainly, never dressed as an answer."""
    type: Literal["notice"] = "notice"
    kind: Literal["refused", "unavailable", "limit", "error"]
    text: str


# Copied from the answer's ``investigation`` (``agents/investigation/wire.py``), never computed here.
# The plan and the findings' lines are written by code; the summary above them is the checked
# words. A progress snapshot (status ``working``) carries the plan and the findings so far
# only: no summary, no data notes, nothing the checker has not passed.

AgentName = Literal["sales", "forecast", "documents", "relationships"]


class PlanTask(_Block):
    """One lane of the plan: one agent, one ask, its own steps as it takes them."""
    id: str
    agent: AgentName
    label: str                        # "Sales analyst"
    ask: str
    round: Literal[1, 2] = 1          # 2: a follow-up the planner added after round 1 was checked
    status: Literal["queued", "running", "done", "failed", "skipped"] = "queued"
    steps: list[str] = []
    ms: int | None = None
    note: str = ""                    # why it failed or was skipped, in plain words


class Plan(_Block):
    """Who made the plan and why, its tasks, the run's status and its totals."""
    type: Literal["plan"] = "plan"
    status: Literal["planning", "running", "writing", "done", "partial"]
    plan_by: Literal["planner", "standard"]
    plan_note: str = ""               # why the planner was or was not asked, in plain words
    understood: list[str] = []
    tasks: list[PlanTask] = []
    model_calls: int = 0
    cost_usd: Number = 0
    ms: int = 0


class ReviewTarget(_Block):
    """A forecast finding's offer to the demand-planning agent (ADR-0036): the series and the
    months outside the band, copied from ``WireFinding.review_target``."""
    series_id: str
    periods: list[str] = Field(min_length=1, max_length=3)


class Finding(_Block):
    """What one task found. ``lines`` are written by code from the rows; ``checked`` is the
    code checker's verdict on this finding against its own rows (None: nothing to check).
    ``review_target``: only on a forecast finding outside the band while demand reviews are on;
    absent from the snapshot otherwise (a page that does not know it ignores it)."""
    type: Literal["finding"] = "finding"
    task_id: str
    agent: AgentName
    agent_label: str
    title: str
    status: Literal["ok", "nothing", "failed", "unchecked"] = "ok"
    lines: list[str] = []
    table: Table | None = None
    sources: list[Source] = []
    queries: list[str] = []
    checked: bool | None = None
    note: str = ""
    review_target: ReviewTarget | None = Field(default=None, exclude_if=lambda v: v is None)


class DataNotes(_Block):
    """The completeness verdict (a period that runs past a source's data), written by code.
    Drawn above the findings. A page that does not know this block skips it; the same notes
    are also in ``Working.assumptions``, which every page draws."""
    type: Literal["data_notes"] = "data_notes"
    items: list[str] = Field(min_length=1)
    basis: str = "Written by code from the data's own dates"


class TraceSpan(_Block):
    """One step of the answer's trace (ADR-0037), numbers and names only: never a question's
    text, an answer, a user id or an error's message (its type only)."""
    name: str                       # "invoke_agent sales", "execute_tool governed_sql", "chat deepseek.v3.2"
    kind: Literal["agent", "tool", "model", "guardrail", "step"]
    depth: int = Field(ge=0)        # 0 = the answer itself
    start_ms: Number                # from the answer's start
    ms: Number
    error: str | None = None        # the error's type, e.g. "OperationalError"
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: Number | None = None
    detail: str | None = None       # e.g. "task t2 · done"


class Trace(_Block):
    """The answer's own trace as a tree, built by code from the spans of this request (no
    query to AWS). Drawn under the answer; a page that does not know it skips it."""
    type: Literal["trace"] = "trace"
    trace_id: str
    total_ms: Number
    cost_usd: Number = 0
    model_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    spans: list[TraceSpan] = []     # depth-first, in start order
    truncated: int = 0              # spans left out past the cap


Block = Annotated[
    Summary | Kpis | Tile | Bars | Line | Band | Share | Names | Table | Sources | Working
    | Question | Notice | DataNotes | Plan | Finding | Trace,
    Field(discriminator="type"),
]


class AnswerState(_Block):
    """The state the AG-UI stream carries once the answer is checked (``STATE_SNAPSHOT``)."""
    version: Literal[1] = BLOCKS_VERSION
    status: str
    question: str
    thread: str | None = None
    blocks: list[Block]


def schema() -> dict[str, Any]:
    """The JSON Schema of ``AnswerState``: what the web types are generated from."""
    return TypeAdapter(AnswerState).json_schema()
