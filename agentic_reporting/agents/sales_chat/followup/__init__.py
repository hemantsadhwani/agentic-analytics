"""Follow-up questions, rewritten by code into one standalone question (ADR-0021). No model.

    last turn:  "What were sales in Canada last month?"   (answered)
    message:    "and France?"
    standalone: "What were sales in France last month?"   ← asked like any other question

The shared pipeline (``chat.ask``) never sees a conversation. It sees one standalone question,
and the user sees it too ("Read as: ..."). So the same standalone question gives the same
answer to everyone, and the audit shows what was really asked.

Only the **last turn of the same thread** is used. Four rules, tried in order:

* **2a. Picking an option.** The last turn asked back (clarify, or not understood with
  options) and the message is an option number ("2", "option 2", "the second one") or names
  exactly one option ("percent"). A ``rephrase`` option becomes the question; a ``metric``
  option re-asks the last question with that metric chosen.
* **2b. Changing a slot.** The last turn was answered, the message names no metric, it has a
  value ("France") or a time phrase ("in 2012"), and every other word is a filler word
  (``FILLER``). The value replaces the last question's value of the same column, by its exact
  position in the text; a value of a new column is added as ", for <value>". The time phrase
  replaces the last one, or is added.
* **2c. Changing the metric.** The last turn was answered, the message starts with a cue
  ("and", "what about"), names a metric, and has no value and no time phrase. The metric's
  words replace the last question's metric words.
* **2d. Otherwise** the message is a new question and nothing is carried over. If it looked
  like a follow-up but no rule could be applied safely, the bot asks for the full question.

**The re-check.** A rewrite by text can go wrong ("Bikes" is inside "Mountain Bikes"). So after
2b or 2c the new question is parsed again by the same code, and it must hold exactly the
intended values, time phrase and metric: the new one present, the old one gone, nothing else
changed. If not, the rewrite is dropped and the bot asks (2d).
"""

from agentic_reporting.agents.sales_chat.followup.carry_over import CANNOT, FollowUp, rewrite
from agentic_reporting.agents.sales_chat.followup.options import FILLER
from agentic_reporting.agents.sales_chat.followup.slots import Slots, add_before_end, parse

__all__ = [
    "CANNOT", "FILLER", "FollowUp", "Slots", "add_before_end", "parse", "rewrite",
]
