"""The planner: which agents to ask, and what (round 1); what to look at next (round 2).

    tasks = plan(run)               # round 1: up to 6 tasks (the rule's own sales task first)
    more = follow_up(run, found)    # round 2: up to 4 tasks, after round 1 is checked

**Round 1's minimum** (``agents.yaml`` ``round1_minimum``, every plan source): code adds a sales
task of its own that runs the first ``cuts_per_task`` standard cuts the scope allows (and a
split the question names), preset, with no model call, marked "added by the playbook rule".
It is one of the round's ``tasks_per_round`` (the planner may plan one fewer), not one of the
planner's ``per_agent`` tasks. Its cuts are claimed before anything runs, so the planner's
sales tasks and the analyst's picks only add to them (a repeat is skipped).

**The model** (``PLANNER_MODEL``, default DeepSeek V3.2; chosen by the R1.0 spike: 73% of plans
fully right against Gemma's 17%) returns a typed ``Plan`` by forced tool use. It writes only an
agent name and a plain ask per task, and one line of reasoning. It never writes a metric, a
filter, a date or a number: code copies the scope into every task.

**Code validates the plan.** Problems a model made (an ask with a number, an empty or very
long ask, the same task twice) get ONE repair with the problems quoted; then the standard plan
in the playbook runs (``plan_source="standard"``). Things a model cannot know are fixed in code
with a note, not repaired: a sales task always exists (code adds it); the forecast task is
dropped when the store holds no matching series or the periods are not whole months; the
relationships task is dropped when no knowledge graph is set up or no name can be looked up;
extra tasks of one agent are dropped (``rules.yaml`` ``per_agent``).

**Round 2** reads the code-written lines of the checked round-1 findings. Document text never
crosses into a prompt: for a documents finding only its sources' titles and ids do. The model
names a mover from an enum of the top movers; code turns that into a drill-down
(``Within``), a document search on the mover's name, or a relationships question. If the model
fails, a code rule (the playbook's ``standard_follow_up``) drills into the biggest mover and
searches the documents for the top movers' names. When the model's round 2 lacks them, code
adds the playbook's ``round2_minimum`` (within the caps): a document search on the top movers'
names, and, with a knowledge graph, "what belongs to" the biggest mover the graph can expand.
Every task code adds says so on the plan (``Task.added_by``).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from agentic_reporting.agents.investigation.limits import CapReached
from agentic_reporting.agents.investigation.lines import nice
from agentic_reporting.agents.investigation.plan import Within
from agentic_reporting.agents.investigation.run import Run
from agentic_reporting.agents.investigation.tasks import (
    Found,
    Plan,
    PlannedTask,
    Task,
    follow_up_model,
)
from agentic_reporting.core import progress, tracing
from agentic_reporting.data.schema_graph import DEFAULT_METRICS

MAX_ASK = 160
PLAN_TOKENS = 700
FOLLOW_TOKENS = 600
# Relationships questions code can write: the cut of a name -> what belongs to it.
RELATIONS = {
    "product_category": "Which product subcategories are in the {m} category?",
    "product_subcategory": "Which product models are in the {m} subcategory?",
    "sales_territory_group": "Which sales territory countries are in the {m} territory group?",
    "sales_territory_country": "Which sales territory regions are in {m}?",
}
_DIGITS_RE = re.compile(r"\d[\d,.]*")


# --- shared ------------------------------------------------------------------------------------

def scope_lines(run: Run) -> list[str]:
    s, pp = run.scope, run.periods
    out = [f"metric: {s.metric_label}"]
    out += [f"filter: {f.label} = {', '.join(f.values)}" for f in s.filters]
    out += [f"period A (earlier): {nice(pp.a)}", f"period B (later): {nice(pp.b)}"]
    if run.named_cuts:
        out.append("the question names the split: " + ", ".join(run.named_cuts))
    return out


def _years(run: Run) -> set[str]:
    return {d[:4] for d in (run.periods.a.start, run.periods.a.end, run.periods.b.start,
                            run.periods.b.end)}


def ask_problems(ask: str, run: Run, names: set[str] | None = None) -> list[str]:
    """An ask is plain words: not empty, not long, and no number (a year of the periods and
    a digit inside a name from the data are allowed)."""
    a = ask.strip()
    if not a:
        return ["an ask is empty"]
    out = [f"the ask {a[:60]!r} is longer than {MAX_ASK} characters"] if len(a) > MAX_ASK else []
    masked = a
    for n in sorted(names or set(), key=len, reverse=True):
        masked = re.sub(re.escape(n), " ", masked, flags=re.I)
    bad = [m.group(0) for m in _DIGITS_RE.finditer(masked)
           if m.group(0).rstrip(".,") not in _years(run) and not re.fullmatch(r"q?[1-4]", m.group(0))]
    if bad:
        out.append(f"the ask {a[:60]!r} holds numbers {bad}: asks are plain words, code adds "
                   "every number")
    return out


def availability(run: Run, round_: int = 1) -> dict[str, str]:
    """Per agent: "available" or "not available: <why>". Code decides, from the scope."""
    from agentic_reporting.agents.investigation.forecast_evidence import months_of, series_for
    out = {"sales": "available"}
    table = _table(run)
    if run.forecasts is None:
        out["forecast"] = "not available: no forecast store is set up here"
    elif round_ > 1:
        out["forecast"] = "not available: the forecast check runs in round 1 only"
    else:
        args, _, why = series_for(run.scope, table)
        if args is None:
            out["forecast"] = f"not available: {why}"
        elif months_of(run.periods.b) is None:
            out["forecast"] = "not available: the later period is not whole calendar months"
        else:
            out["forecast"] = "available"
    out["documents"] = "available" if run.docs is not None else \
        "not available: no documents are set up here"
    if run.graph is None:
        out["relationships"] = "not available: no knowledge graph is set up here"
    elif round_ == 1 and not _relation_target(run):
        out["relationships"] = ("not available in round 1: the question names nothing to look "
                                "up; it can run in round 2 on the biggest mover")
    else:
        out["relationships"] = "available"
    return out


def _table(run: Run) -> str:
    from agentic_reporting.agents.sales_chat.chat import knowledge
    g, _ = knowledge(run.db)
    return g.nodes[f"metric:{run.scope.metric}"]["table"]


def _relation_target(run: Run) -> tuple[str, str] | None:
    """(name, cut) of a filter in the scope that the knowledge graph can expand."""
    from agentic_reporting.agents.investigation.dims import catalogue
    by_col = {d.column: d.name for d in catalogue()}
    for f in run.scope.filters:
        cut = by_col.get(f.column)
        if cut in RELATIONS and len(f.values) == 1:
            return f.values[0], cut
    return None


@dataclass(frozen=True)
class ModelAsk:
    """One request to the planner model; ``prompt`` names the file that ``system`` was filled from."""
    prompt: str
    system: str
    user: str
    schema: type[BaseModel]
    max_tokens: int


def _call(run: Run, ask: ModelAsk, problems: list[str] | None, previous: str | None) -> BaseModel:
    """One forced-tool-use call through the metered planner; raises on any failure."""
    content = ask.user
    if problems:
        content += ("\n\nREPAIR: your previous answer was rejected: " + json.dumps(problems)
                    + f"\nPrevious answer: {previous or ''}\nAnswer again, fixing every problem.")
    with tracing.using(run.pb.prompts[ask.prompt]):
        resp = run.planner.complete(system=ask.system, max_tokens=ask.max_tokens, schema=ask.schema,
                                    messages=[{"role": "user", "content": content}])
    if isinstance(resp.parsed, BaseModel):
        return resp.parsed
    return ask.schema.model_validate_json(resp.text)


def ask_model(run: Run, ask: ModelAsk, validate: Any, extra_problems: list[str] | None = None
              ) -> tuple[Any, str, list[str], dict[str, Any]]:
    """The model, then ``validate(parsed) -> (value, problems)``, ONE repair with the problems
    quoted. Returns ``(value or None, source, problems, record)``; source is ``model``,
    ``repaired`` or ``failed``. A cap stops at once (``failed``, the cap in the record)."""
    rec: dict[str, Any] = {"attempts": []}
    problems = list(extra_problems or []) or None
    previous: str | None = None
    for attempt in range(2):
        try:
            parsed = _call(run, ask, problems if attempt else None, previous)
        except CapReached as e:
            rec["cap"] = e.kind
            rec["attempts"].append({"error": f"cap: {e}"})
            return None, "failed", [str(e)], rec
        except (ValidationError, ValueError) as e:
            problems = [f"the reply did not fit the schema: {str(e)[:300]}"]
            previous = None
            rec["attempts"].append({"error": problems[0]})
            continue
        except Exception as e:  # noqa: BLE001  any model failure falls back to code
            rec["attempts"].append({"error": f"{type(e).__name__}: {str(e)[:200]}"})
            return None, "failed", [f"{type(e).__name__}: {str(e)[:200]}"], rec
        value, problems = validate(parsed)
        rec["attempts"].append({"reply": parsed.model_dump(), "problems": problems})
        if not problems:
            return value, "repaired" if attempt else "model", [], rec
        previous = parsed.model_dump_json()
    return None, "failed", problems or [], rec


REWORDED = "ask reworded by the playbook rule"


def cause_ask_problems(ask: str, run: Run) -> list[str]:
    """An ask is shown on the plan, and the product never states a cause: a cause word in it is
    a problem (``rules.yaml`` ``cause_words``, whole words, any case)."""
    found = [w for w in run.pb.rules.cause_words if re.search(rf"(?i)\b{re.escape(w)}\b", ask)]
    return [f"the ask {ask[:60]!r} states a cause ('{w}'): ask where the change sits or what "
            "was recorded, never what drove or caused it" for w in found]


def standard_ask(run: Run, agent: str, round_: int) -> str:
    """The catalogue's standard ask for ``agent``: the standard plan's (round 1) or the
    standard follow-up's (round 2), else the other one's."""
    first, second = ((run.pb.agents.standard_plan, run.pb.agents.standard_follow_up)
                     if round_ == 1 else
                     (run.pb.agents.standard_follow_up, run.pb.agents.standard_plan))
    return next((s.ask for s in [*first, *second] if s.agent == agent),
                "Where does the change sit?")


# --- round 1 -------------------------------------------------------------------------------------

def _to_tasks(run: Run, planned: list[PlannedTask], avail: dict[str, str],
              reworded: set[int] | None = None, reserved: int = 0) -> tuple[list[Task], list[str]]:
    """Code's part: per-agent limits, availability, the sales task, the relationships target.
    ``reserved``: the round's tasks code adds itself (round 1's minimum), counted in the cap."""
    notes: list[str] = []
    per = run.pb.rules.per_agent
    count: dict[str, int] = {}
    out: list[Task] = []
    for p in planned:
        count[p.agent] = count.get(p.agent, 0) + 1
        if count[p.agent] > per.get(p.agent, 1):
            notes.append(f"dropped a {p.agent} task: at most {per.get(p.agent, 1)} a round")
            continue
        t = Task(id=run.new_id(), agent=p.agent, ask=p.ask.strip(), round=1)
        if id(p) in (reworded or set()):
            t.added_by = REWORDED
        if avail.get(p.agent, "").startswith("not available"):
            t.status, t.note = "skipped", avail[p.agent].replace("not available: ", "")
        elif p.agent == "relationships":
            target = _relation_target(run)
            if target:
                t.mover, t.mover_cut = target
        out.append(t)
    if not any(t.agent == "sales" and t.status != "skipped" for t in out):
        std = next(s for s in run.pb.agents.standard_plan if s.agent == "sales")
        out.insert(0, Task(id=run.new_id(), agent="sales", ask=std.ask, round=1))
        notes.append("added a sales task: one always runs")
    live = [t for t in out if t.status != "skipped"]
    cap = max(1, run.caps.tasks_per_round - reserved)
    for t in live[cap:]:
        t.status, t.note = "skipped", f"more than {run.caps.tasks_per_round} tasks in a round"
    return out, notes


def standard_plan(run: Run, avail: dict[str, str], reserved: int = 0
                  ) -> tuple[list[Task], list[str]]:
    planned = [PlannedTask(agent=s.agent, ask=s.ask) for s in run.pb.agents.standard_plan]
    return _to_tasks(run, planned, avail, reserved=reserved)


MINIMUM_NOTE = "added by the playbook rule (the standard splits, run by code: no model call)"


def round1_minimum(run: Run) -> Task | None:
    """Round 1's minimum (``agents.yaml`` ``round1_minimum``): a sales task with the first
    ``cuts_per_task`` standard cuts this scope allows, plus a split the question names, preset
    (no model call). Its cuts are claimed for it now, before any task runs, so no other task
    measures them again. None when the playbook has no minimum or the scope allows none."""
    spec = run.pb.agents.round1_minimum
    if spec is None:
        return None
    from agentic_reporting.agents.investigation.agents import cut_key
    from agentic_reporting.agents.investigation.dims import allowed
    options = allowed(run.scope, run.db)
    std = [c for c in run.pb.agents.standard_cuts if c in options][:run.caps.cuts_per_task]
    cuts = list(dict.fromkeys([*(c for c in run.named_cuts if c in options), *std]))
    if not cuts:
        return None
    t = Task(id=run.new_id(), agent="sales", ask=spec.ask, round=1, cuts=cuts,
             added_by=MINIMUM_NOTE)
    run.minimum_task, run.minimum_cuts = t.id, cuts
    for c in cuts:
        run.claim(cut_key(c, None), t.id)
    return t


def plan(run: Run) -> tuple[list[Task], str, list[str]]:
    """Round 1: ``(tasks, plan_source, notes)``; round 1's minimum first, in every source."""
    minimum = round1_minimum(run)
    reserved = 1 if minimum is not None else 0
    first = [minimum] if minimum is not None else []
    lead = ([f"added the standard splits ({', '.join(minimum.cuts)}) by the playbook rule"]
            if minimum is not None else [])
    most = max(1, run.caps.tasks_per_round - reserved)
    avail = availability(run, 1)
    system = run.pb.prompt("planner", catalogue=run.pb.catalogue())
    user = "\n".join([f"QUESTION: {run.question}", "SCOPE (resolved by code):",
                      *[f"- {x}" for x in scope_lines(run)], "AVAILABLE:",
                      *[f"- {a}: {v}" for a, v in avail.items()],
                      "", "Return the plan as JSON only."])
    names = {v for f in run.scope.filters for v in f.values}
    seen_calls: list[int] = []
    reworded: set[int] = set()

    def validate(p: Plan) -> tuple[list[PlannedTask], list[str]]:
        seen_calls.append(1)
        problems: list[str] = []
        seen = set()
        for t in p.tasks:
            if causes := cause_ask_problems(t.ask, run):
                if len(seen_calls) == 1:        # one repair with the problem quoted
                    problems += causes
                else:                           # still there: the catalogue's ask instead
                    t.ask = standard_ask(run, t.agent, 1)
                    reworded.add(id(t))
            problems += ask_problems(t.ask, run, names)
            key = (t.agent, " ".join(t.ask.lower().split()))
            if key in seen:
                problems.append(f"the task {t.agent}: {t.ask[:60]!r} is listed twice")
            seen.add(key)
        if len(p.tasks) > most:
            problems.append(f"{len(p.tasks)} tasks: at most {most}")
        return p.tasks, problems

    with progress.stage("plan"):
        planned, source, problems, rec = ask_model(
            run, ModelAsk("planner", system, user, Plan, PLAN_TOKENS), validate)
    run.record["planner"] = {**rec, "source": source, "problems": problems}
    if planned is None:
        tasks, notes = standard_plan(run, avail, reserved)
        reason = ("the model-call limit was reached" if rec.get("cap") else
                  "the planner's plan failed twice" if problems else "the planner failed")
        return first + tasks, "standard", [f"standard plan: {reason}", *lead, *notes]
    tasks, notes = _to_tasks(run, planned, avail, reworded, reserved)
    if reworded:
        notes.append(f"{len(reworded)} ask(s) reworded by the playbook rule (a cause word)")
    run.record["planner"]["reasoning"] = rec["attempts"][-1]["reply"].get("reasoning")
    return first + tasks, "planner", [*lead, *notes]


# --- round 2 -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Mover:
    """A part that moved with the total: its name, the cut it is a member of, its share of the
    WHOLE change (code: its change over the scope's total change), and whether it came from a
    drill-down (then it cannot be drilled into again: one level of ``Within`` only)."""
    label: str
    cut: str
    share: float
    nested: bool = False


def movers(run: Run, found: list[Found]) -> list[Mover]:
    """The top two members of each checked sales cut that moved with the total (drill-downs
    included), biggest share of the whole change first, one entry per name."""
    from agentic_reporting.agents.investigation.cuts import NO_LABEL
    whole = run.total.change
    out: dict[str, Mover] = {}
    for f in found:
        c = f.cut
        if f.wire.agent != "sales" or c is None or f.wire.status != "ok" or not f.wire.checked:
            continue
        if c.dimension is None or not whole:
            continue
        ranked = sorted((m for m in c.members if m.change and m.label != NO_LABEL
                         and m.change / whole > 0), key=lambda m: -(m.change or 0) / whole)[:2]
        for m in ranked:
            mv = Mover(m.label, c.dimension, (m.change or 0) / whole, c.within is not None)
            if m.label not in out or (out[m.label].nested and not mv.nested) or (
                    out[m.label].nested == mv.nested and out[m.label].share < mv.share):
                out[m.label] = mv
    return sorted(out.values(), key=lambda x: -x.share)


def _drill_cuts(run: Run, cut: str, member: str) -> list[str]:
    from agentic_reporting.agents.investigation.cuts import _within_filter
    from agentic_reporting.agents.investigation.dims import allowed
    try:
        f = _within_filter(Within(dimension=cut, member=member), run.scope, run.db,
                           DEFAULT_METRICS)
    except Exception:  # noqa: BLE001  a cut that cannot be used here offers no drill
        return []
    return allowed(run.scope.model_copy(update={"filters": [*run.scope.filters, f]}), run.db)


def finding_digest(found: list[Found]) -> list[str]:
    """What round 2 may read: code-written lines; for documents only the sources' titles and
    ids (their text never crosses into a prompt)."""
    out = []
    for f in found:
        w = f.wire
        if w.agent == "documents":
            src = "; ".join(f"[{s.id}] {s.title}" for s in w.sources) or "nothing found"
            out.append(f"{w.title} ({w.status}): {src}")
        else:
            out.append(f"{w.title} ({w.status}" + (", checked" if w.checked else "") + ")")
            out += [f"  {line}" for line in w.lines[:6]]
    return out


def _round2_task(run: Run, agent: str, ask: str, mover: Mover,
                 avail: dict[str, str]) -> tuple[Task | None, str]:
    if avail.get(agent, "").startswith("not available"):
        return None, f"{agent} is {avail[agent]}"
    t = Task(id="", agent=agent, ask=ask.strip(), round=2, mover=mover.label,
             mover_cut=mover.cut)
    if agent == "sales":
        if mover.nested:
            return None, (f"{mover.label} comes from a drill-down already; pick a mover of a "
                          "first-round cut")
        if not _drill_cuts(run, mover.cut, mover.label):
            return None, f"no cut can split {mover.label} further"
        t.within = Within(dimension=mover.cut, member=mover.label)
    elif agent == "documents":
        t.terms = [mover.label]
    elif agent == "relationships" and mover.cut not in RELATIONS:
        return None, f"the knowledge graph lists no members of a {mover.cut.replace('_', ' ')}"
    return t, ""


def _documents_for_movers(run: Run, top: list[Mover], avail: dict[str, str],
                          ask: str) -> Task | None:
    """One document search on the top movers' names (code adds it when round 2 has none)."""
    t, _ = _round2_task(run, "documents", ask, top[0], avail)
    if t is not None:
        t.terms = list(dict.fromkeys(m.label for m in top[:2]))
        t.mover = ", ".join(t.terms)
    return t


PLAYBOOK_RULE = "added by the playbook rule"


def round2_minimum(run: Run, top: list[Mover], avail: dict[str, str], tasks: list[Task]
                   ) -> tuple[list[Task], list[str]]:
    """The playbook's minimum for round 2 (``agents.yaml`` ``round2_minimum``), added by code
    when the model's tasks lack it, while the follow-up cap leaves room: a document search on
    the top movers' names; when a promotion ran at the same time, the biggest mover split by
    promotion type (the coincidence tested, not just listed); with a knowledge graph, what
    belongs to the biggest mover the graph can expand (``RELATIONS``: a product category,
    subcategory, sales territory group or country). Returns ``(added tasks, notes)``."""
    asks = {m.agent: m.ask for m in run.pb.agents.round2_minimum}
    room = run.caps.follow_up_tasks - len(tasks)
    added: list[Task] = []
    notes: list[str] = []
    if (room > 0 and "documents" in asks and not any(t.agent == "documents" for t in tasks)
            and (t := _documents_for_movers(run, top, avail, asks["documents"])) is not None):
        t.added_by = f"{PLAYBOOK_RULE} (a document search on the top movers' names)"
        added.append(t)
        notes.append("added a document search on the top movers' names")
        room -= 1
    if room > 0 and "sales" in asks and (t := _promotion_split(run, top[0], tasks, asks["sales"])):
        t.added_by = f"{PLAYBOOK_RULE} (a promotion ran at the same time: the mover split by " \
                     "promotion type)"
        added.append(t)
        notes.append(f"added a split of {top[0].label} by promotion type")
        room -= 1
    big = next((m for m in top if m.cut in RELATIONS), None)
    if (room > 0 and big is not None and "relationships" in asks
            and not any(t.agent == "relationships" for t in tasks)):
        t, _ = _round2_task(run, "relationships", asks["relationships"].format(mover=big.label),
                            big, avail)
        if t is not None:
            t.added_by = f"{PLAYBOOK_RULE} (what belongs to the biggest mover the graph can expand)"
            added.append(t)
            notes.append(f"added a relationships task on {big.label}")
    return added, notes


PROMOTION_CUT = "promotion_type"


def promotions_eligible(run: Run) -> bool:
    """At least one promotion counts for this scope and these periods (code: the documents
    agent's own eligibility, whatever the model cited). False with no documents set up."""
    if run.docs is None:
        return False
    from agentic_reporting.agents.investigation.agents import eligible
    try:
        cands, _ = eligible(run, Task(id="", agent="documents", ask=""))
    except Exception:  # noqa: BLE001  no eligibility, no rule
        return False
    return any(c.source == "promotion" for c in cands)


def _promotion_split(run: Run, mover: Mover, tasks: list[Task], ask: str) -> Task | None:
    """The biggest mover split by promotion type (inside it, a drill-down mover too): a preset
    cut, no model call. None when no promotion is eligible, the cut is not allowed inside the
    mover, or a task already splits that mover: then the split is required of that task
    (``Task.require``), so it runs once, inside the model's own task."""
    if PROMOTION_CUT not in _drill_cuts(run, mover.cut, mover.label):
        return None
    if not promotions_eligible(run):
        return None
    same = [t for t in tasks if t.agent == "sales" and t.within is not None
            and t.within.member == mover.label]
    if same:
        if PROMOTION_CUT not in [*same[0].cuts, *same[0].require]:
            same[0].require.append(PROMOTION_CUT)
            same[0].added_by = "the playbook rule added the split by promotion type"
        return None
    return Task(id="", agent="sales", ask=ask.format(mover=mover.label), round=2,
                within=Within(dimension=mover.cut, member=mover.label), cuts=[PROMOTION_CUT],
                mover=mover.label, mover_cut=mover.cut)


def standard_follow_up(run: Run, top: list[Mover], avail: dict[str, str]) -> list[Task]:
    out = []
    first = next((m for m in top if not m.nested), top[0])
    for s in run.pb.agents.standard_follow_up:
        if s.agent == "documents":
            t = _documents_for_movers(run, top, avail, s.ask)
        else:
            t, _ = _round2_task(run, s.agent, s.ask, first, avail)
        if t:
            t.added_by = f"{PLAYBOOK_RULE} (the follow-up model failed)"
            out.append(t)
    return out[:run.caps.follow_up_tasks]


def follow_up(run: Run, found: list[Found]) -> tuple[list[Task], str, list[str]]:
    """Round 2: ``(tasks, source, notes)``; source is ``model``, ``repaired``, ``standard``
    or ``none``. Code adds the playbook's round-2 minimum the model did not ask for
    (``round2_minimum``: what was recorded about the parts that moved is always looked for;
    with a knowledge graph, what belongs to the biggest mover it can expand)."""
    top = movers(run, found)
    if not top or run.caps.follow_up_tasks == 0:
        return [], "none", ["no second round: no checked part moved with the total"]
    avail = availability(run, 2)
    schema = follow_up_model([m.label for m in top])
    system = run.pb.prompt("follow_up", max_tasks=run.caps.follow_up_tasks,
                           catalogue=run.pb.catalogue())
    round1 = {" ".join(t.ask.lower().split()) for t in run.board.tasks.values() if t.round == 1}
    check = _FollowUpCheck(run, {m.label: m for m in top}, avail, round1)
    user = _follow_up_message(run, found, top, avail)
    ask = ModelAsk("follow_up", system, user, schema, FOLLOW_TOKENS)
    with progress.stage("follow_up"):
        tasks, source, problems, rec = ask_model(run, ask, check)
    run.record["follow_up"] = {**rec, "source": source, "problems": problems}
    notes = []
    if tasks is None:
        tasks = standard_follow_up(run, top, avail)
        source = "standard"
        notes.append("second round by code rule: the follow-up model failed")
    added, more = round2_minimum(run, top, avail, tasks)
    tasks += added
    notes += more
    for t in tasks:
        t.id = run.new_id()
    return tasks, source, notes


def _follow_up_message(run: Run, found: list[Found], top: list[Mover],
                       avail: dict[str, str]) -> str:
    """The follow-up model's user message: the question, the scope, round 1's findings (code's
    lines), the movers and what is available."""
    mover_lines = [f"- {m.label}; {m.cut.replace('_', ' ')}"
                   + ("; from a drill-down: documents or relationships only" if m.nested else "")
                   for m in top]
    return "\n".join([f"QUESTION: {run.question}", "SCOPE (resolved by code):",
                      *[f"- {x}" for x in scope_lines(run)], "FINDINGS (written by code):",
                      *finding_digest(found),
                      "MOVERS (name; the cut it is a part of; share of the whole change):",
                      *mover_lines, "AVAILABLE:",
                      *[f"- {a}: {v}" for a, v in avail.items()], "",
                      "Return the follow-up as JSON only."])


@dataclass
class _FollowUpCheck:
    """``ask_model``'s check of the follow-up model's tasks. Its second call checks the repair:
    a cause word still in an ask is then replaced by the catalogue's ask (``REWORDED``)."""
    run: Run
    movers: dict[str, Mover]                 # label -> mover
    avail: dict[str, str]
    round1: set[str]                         # round 1's asks, normalised
    calls: int = 0

    def __call__(self, p: Any) -> tuple[list[Task], list[str]]:
        """The model's tasks that can run, and the problems to quote in a repair."""
        self.calls += 1
        problems: list[str] = []
        out: list[Task] = []
        seen: set[tuple[str, str]] = set()
        for x in p.tasks:
            reword = self._cause_words(x, problems)
            problems += ask_problems(x.ask, self.run, set(self.movers))
            if " ".join(x.ask.lower().split()) in self.round1:
                problems.append(f"the ask {x.ask[:60]!r} repeats a first-round task word for "
                                "word: ask for something the first round did not measure")
            if (x.agent, x.mover) in seen:
                problems.append(f"{x.agent} on {x.mover} is listed twice")
                continue
            seen.add((x.agent, x.mover))
            t, why = _round2_task(self.run, x.agent, x.ask, self.movers[x.mover], self.avail)
            if t is None:
                problems.append(f"{x.agent} on {x.mover} cannot run: {why}")
                continue
            if reword:
                t.added_by = REWORDED
            out.append(t)
        if len(p.tasks) > self.run.caps.follow_up_tasks:
            problems.append(f"at most {self.run.caps.follow_up_tasks} tasks")
        return out, problems

    def _cause_words(self, x: Any, problems: list[str]) -> bool:
        """A cause word in the ask: quoted on the first call, replaced on the repair. True when
        the ask was replaced."""
        causes = cause_ask_problems(x.ask, self.run)
        if not causes:
            return False
        if self.calls == 1:
            problems += causes
            return False
        x.ask = standard_ask(self.run, x.agent, 2)
        return True
