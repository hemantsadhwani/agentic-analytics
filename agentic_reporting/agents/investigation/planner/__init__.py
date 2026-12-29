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

from agentic_reporting.agents.investigation.planner.asks import scope_lines
from agentic_reporting.agents.investigation.planner.available import RELATIONS, availability
from agentic_reporting.agents.investigation.planner.model_call import ModelAsk, ask_model
from agentic_reporting.agents.investigation.planner.moved_parts import _drill_cuts, movers
from agentic_reporting.agents.investigation.planner.round_one import plan, round1_minimum, standard_plan
from agentic_reporting.agents.investigation.planner.round_two import finding_digest, follow_up
from agentic_reporting.agents.investigation.planner.round_two_tasks import (
    PLAYBOOK_RULE,
    round2_minimum,
    standard_follow_up,
)

__all__ = [
    "ModelAsk", "PLAYBOOK_RULE", "RELATIONS", "_drill_cuts", "ask_model", "availability",
    "finding_digest", "follow_up", "movers", "plan", "round1_minimum", "round2_minimum", "scope_lines",
    "standard_follow_up", "standard_plan",
]
