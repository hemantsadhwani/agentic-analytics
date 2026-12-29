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

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agentic_reporting.agents.sales_chat.chat import ChatAnswer
from agentic_reporting.agents.sales_chat.forecast_chat import NEXT_RE
from agentic_reporting.agents.sales_chat.timeframe import MONTHS, resolve, resolve_two
from agentic_reporting.data.schema_graph import STOP, link, stem, tokens

# A message that starts like this is meant to lean on the last question.
CUE_RE = re.compile(r"^\W*(?:and|also|then|now|instead|plus|what\s+about|how\s+about|"
                    r"what\s+of|same\s+for|same\s+but|vs|versus)\b", re.I)
# Words a slot-change follow-up may hold besides its value or time phrase. "not", "except",
# "without", "by" are NOT here: "and not France?" must never become "for France".
FILLER = frozenset([
    "and", "also", "then", "now", "instead", "plus", "what", "about", "how", "for", "in", "on",
    "of", "at", "to", "the", "a", "an", "same", "only", "just", "please", "show", "me", "tell",
    "give", "vs", "versus", "with", "was", "were", "is", "are", "it", "that", "those", "them",
    "again", "too", "but", "one", "option", "many", "much", "did", "do", "does", "there",
])
_WORD = re.compile(r"[a-z0-9]+")
_PROBE = date(2000, 1, 1)      # time phrases are found by their words; the dates do not matter
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "1st": 1, "2nd": 2,
             "3rd": 3, "4th": 4, "5th": 5}
_NUMBER_RE = re.compile(r"^(?:option|number|no|#)?\s*(\d{1,2})$")
_ORDINAL_RE = re.compile(r"^(?:the\s+)?(" + "|".join(_ORDINALS) + r")(?:\s+(?:one|option))?$")
CANNOT = "I could not carry your last question over. Please ask the full question."


# --- reading a question: its values, time phrase and metric -------------------------------

@dataclass
class Slots:
    """What one question asks for, with where each part sits in the text."""
    values: list[Any] = field(default_factory=list)            # ValueMatch, in text order
    spans: list[tuple[int, int]] = field(default_factory=list)  # character span of each value
    time: str | None = None           # the time words, lower case: "last month"
    time_kind: str | None = None      # "one" period, "two" periods, or "next" (a forecast)
    metric: str | None = None         # the governed metric (or the one the user picked)
    metric_words: list[str] = field(default_factory=list)       # word stems that named it
    ambiguous: str | None = None      # a word with two meanings ("margin"), if no metric

    def key(self) -> tuple[Any, ...]:
        """Everything the re-check compares. Positions are left out on purpose."""
        return (sorted((m.column, m.value) for m in self.values), self.time_kind, self.time,
                self.metric, self.ambiguous)


def words_at(text: str) -> list[tuple[str, int, int]] | None:
    """(word, start, end) for each word, the same words the value index sees. ``None`` when
    lower-casing changes the text's length (rare letters): positions would not line up."""
    low = text.lower()
    if len(low) != len(text):
        return None
    return [(m.group(0), m.start(), m.end()) for m in _WORD.finditer(low)]


def parse(text: str, g: Any, idx: Any, metric: str | None = None) -> Slots | None:
    """Read ``text`` with the same code the pipeline uses. ``metric``: one the user picked."""
    ws = words_at(text)
    if ws is None:
        return None
    matches = idx.match(text)
    spans = [(ws[m.start][1], ws[m.end - 1][2]) for m in matches]
    taken = {i for m in matches for i in range(m.start, m.end)}
    rest = " ".join(w for i, (w, _, _) in enumerate(ws) if i not in taken)
    s = Slots(values=matches, spans=spans)
    if two := resolve_two(rest, _PROBE):
        s.time, s.time_kind = " ".join(two.words.split()), "two"
    elif tr := resolve(rest, _PROBE):
        s.time, s.time_kind = tr.phrase, "one"
    elif nx := NEXT_RE.search(rest):
        s.time, s.time_kind = " ".join(nx.group(0).lower().split()), "next"
    lr = link(rest, g)
    if lr.metrics:
        s.metric = lr.metrics[0]
        said = lr.evidence.get(f"metric:{s.metric}", "").removeprefix("matched ")
        s.metric_words = tokens(ast.literal_eval(said)) if said else []
    elif lr.clarify:
        s.ambiguous = lr.clarify["phrase"]
        s.metric_words = tokens(s.ambiguous)
    if metric:                      # the user chose the meaning: the word is settled
        s.metric, s.ambiguous = metric, None
    return s


def _overlaps(a: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    return any(a[0] < e and s < a[1] for s, e in spans)


def locate_stems(text: str, stems: list[str], avoid: list[tuple[int, int]]) -> tuple[int, int] | None:
    """The one place where ``stems`` (stop words skipped) sit next to each other in ``text``.
    None if they are not one run, or the run appears twice: never guess which."""
    ws = words_at(text) or []
    content = [(stem(w), s, e) for w, s, e in ws if w not in STOP]
    n = len(stems)
    hits = [(content[i][1], content[i + n - 1][2]) for i in range(len(content) - n + 1)
            if n and [c[0] for c in content[i:i + n]] == stems]
    hits = [h for h in hits if not _overlaps(h, avoid)]
    return hits[0] if len(hits) == 1 else None


def locate_words(text: str, words: list[str], avoid: list[tuple[int, int]]) -> tuple[int, int] | None:
    """The one place where these exact words follow each other in ``text`` (any case)."""
    ws = words_at(text) or []
    n = len(words)
    hits = [(ws[i][1], ws[i + n - 1][2]) for i in range(len(ws) - n + 1)
            if n and [w for w, _, _ in ws[i:i + n]] == words]
    hits = [h for h in hits if not _overlaps(h, avoid)]
    return hits[0] if len(hits) == 1 else None


def add_before_end(text: str, addition: str) -> str:
    """``"Sales in 2013?"`` + ``", for France"`` → ``"Sales in 2013, for France?"``."""
    s = text.rstrip()
    if s and s[-1] in "?.!":
        return s[:-1].rstrip() + addition + s[-1]
    return s + addition


# --- the four rules ----------------------------------------------------------------------

@dataclass
class FollowUp:
    """The result: the question to ask, or (``clarify``) an answer that asks back instead."""
    standalone: str
    metric: str | None = None         # a metric chosen from options; passed to chat.ask
    rule: str = "new"                 # option | slot | metric | new | cannot
    note: str = ""                    # one plain sentence for the user's "rewrites"
    clarify: ChatAnswer | None = None


def leftover(message: str, ms: Slots, skip: tuple[int, int] | None = None) -> list[str]:
    """The message's words that are not its value, its time phrase or ``skip``."""
    ws = words_at(message) or []
    out = [w for w, s, e in ws if not _overlaps((s, e), ms.spans)
           and not (skip and _overlaps((s, e), [skip]))]
    if ms.time:                       # take the time words out once, in order
        tw = ms.time.split()
        for i in range(len(out) - len(tw) + 1):
            if out[i:i + len(tw)] == tw:
                return out[:i] + out[i + len(tw):]
    return out


def slot_shaped(message: str, ms: Slots) -> bool:
    return (ms.metric is None and ms.ambiguous is None and bool(ms.values or ms.time)
            and set(leftover(message, ms)) <= FILLER)


def metric_shaped(message: str, ms: Slots) -> tuple[int, int] | None:
    """The message's metric words if it is a 2c follow-up, else None. A word with two
    meanings ("and margin?") counts: the rewritten question then asks back, as it would."""
    if not CUE_RE.match(message) or not (ms.metric or ms.ambiguous) or ms.values or ms.time:
        return None
    span = locate_stems(message, ms.metric_words, [])
    if span and set(leftover(message, ms, span)) <= FILLER:
        return span
    return None


def _with_in(phrase: str, before: str) -> str:
    """"2012" after "France" reads badly: put "in" before a bare year, quarter or month."""
    first = phrase.split()[0]
    bare = first.isdigit() or first in MONTHS or re.fullmatch(r"q[1-4]", first) is not None
    prev = (before.split() or [""])[-1].lower()
    return f"in {phrase}" if bare and prev not in ("in", "during", "for", "of") else phrase


@dataclass
class _SlotChanges:
    """Rule 2b's changes to the last question: (start, end, new text) edits, and phrases to add
    at its end."""
    edits: list[tuple[int, int, str]] = field(default_factory=list)
    adds: list[str] = field(default_factory=list)


def _change_values(ps: Slots, ms: Slots, changes: _SlotChanges) -> bool:
    """Each value in the message replaces the last question's value of the same column, or is
    added. False when that is not safe to decide."""
    cols = [m.column for m in ms.values]
    if len(cols) != len(set(cols)):
        return False                  # two values of one column: which one replaces what?
    for m in ms.values:
        same = [i for i, p in enumerate(ps.values) if p.column == m.column]
        if len(same) > 1:
            return False              # the last question named two of them
        if same:
            changes.edits.append((*ps.spans[same[0]], m.value))
        else:
            changes.adds.append(f", for {m.value}")
    return True


def _change_time(prev: str, ps: Slots, message: str, ms: Slots, changes: _SlotChanges) -> bool:
    """The message's time phrase replaces the last question's, or is added. False when it
    cannot be placed safely."""
    if ps.time_kind == "two" and ms.time_kind != "two":
        return False                  # which of the two periods would it replace?
    typed_at = locate_words(message, ms.time.split(), ms.spans)
    typed = message[typed_at[0]:typed_at[1]] if typed_at else ms.time
    if not ps.time:
        changes.adds.append(", " + _with_in(typed, ","))
        return True
    at = locate_words(prev, ps.time.split(), ps.spans)
    if at is None:
        return False                  # cannot find the old time words exactly: do not guess
    start = at[0]
    new_text = _with_in(typed, "")
    if new_text != typed and prev[:start].lower().endswith("the "):
        start -= 4                    # "in the last 10 days" → "in 2013", not "in the 2013"
    changes.edits.append((start, at[1], _with_in(typed, prev[:start])))
    return True


def _apply_edits(prev: str, edits: list[tuple[int, int, str]]) -> str | None:
    """``prev`` with each edit made, from the end backwards; None if two edits overlap."""
    edits = sorted(edits, reverse=True)
    for (s1, _, _), (_, e2, _) in zip(edits, edits[1:], strict=False):
        if e2 > s1:
            return None               # two edits touch the same words
    new = prev
    for s, e, text in edits:
        new = new[:s] + text + new[e:]
    return new


def change_slots(prev: str, ps: Slots, message: str, ms: Slots) -> str | None:
    """Rule 2b. The new question, or None if it cannot be done safely."""
    changes = _SlotChanges()
    if not _change_values(ps, ms, changes):
        return None
    if ms.time and not _change_time(prev, ps, message, ms, changes):
        return None
    new = _apply_edits(prev, changes.edits)
    if new is None:
        return None
    return add_before_end(new, "".join(changes.adds))


def expected_key(values: list[tuple[str, str]], kind: str | None, time: str | None,
                 metric: str | None, ambiguous: str | None) -> tuple[Any, ...]:
    return (sorted(values), kind, time, metric, ambiguous)


def change_metric(prev: str, ps: Slots, message: str, mspan: tuple[int, int]) -> str | None:
    """Rule 2c. The last question with its metric words swapped, or None."""
    at = locate_stems(prev, ps.metric_words, ps.spans)
    if at is None:
        return None                   # the old metric words are not one run: do not guess
    return prev[:at[0]] + message[mspan[0]:mspan[1]] + prev[at[1]:]


def recheck(new: str, g: Any, idx: Any, want: tuple[Any, ...], metric: str | None) -> bool:
    """Parse the rewrite again: it must hold exactly the intended slots, nothing else."""
    ns = parse(new, g, idx, metric)
    return ns is not None and ns.key() == want


def option_words(o: dict[str, Any], g: Any) -> set[str]:
    words = set(tokens(o["label"]))
    if "usd" in words:
        words.add("dollar")
    if o.get("metric") and f"metric:{o['metric']}" in g:
        d = g.nodes[f"metric:{o['metric']}"]
        for phrase in [d["name"].replace("_", " "), d["label"], *d["synonyms"]]:
            words |= set(tokens(phrase))
    return words


def pick_option(message: str, options: list[dict[str, Any]], g: Any) -> int | None:
    """Rule 2a: the index of the option the message picks, or None."""
    s = " ".join(_WORD.findall(message.lower()))
    if not s or not options:
        return None
    n = None
    if m := _NUMBER_RE.match(s):
        n = int(m.group(1))
    elif m := _ORDINAL_RE.match(s):
        n = _ORDINALS[m.group(1)]
    if n is not None:
        return n - 1 if 1 <= n <= len(options) else None
    labels = [" ".join(_WORD.findall(o["label"].lower())) for o in options]
    if labels.count(s) == 1:
        return labels.index(s)
    said = set(tokens(s)) - {stem(w) for w in FILLER}
    if not said:
        return None
    words = [option_words(o, g) for o in options]
    fits = [i for i, w in enumerate(words) if said <= w]
    if len(fits) != 1:
        return None
    others = set().union(*(w for i, w in enumerate(words) if i != fits[0]))
    return fits[0] if said - others else None


def cannot(message: str, prev: str) -> FollowUp:
    ans = ChatAnswer("clarify", message, CANNOT, options=[
        {"label": f"edit your last question: {prev}", "rephrase": prev}])
    return FollowUp(message, rule="cannot", clarify=ans,
                    note="Your message looked like a follow-up, but it could not be carried "
                         "over safely, so nothing was asked.")


@dataclass(frozen=True)
class _Message:
    """The user's new message, its slots, and its follow-up shape: slots only (2b), or the
    span of a new metric (2c)."""
    text: str
    slots: Slots
    is_slot_shaped: bool
    metric_span: tuple[int, int] | None


def _picked_option(message: str, last: dict[str, Any], g: Any) -> FollowUp | None:
    """Rule 2a: the option the message picks from the last answer's options, or None."""
    i = pick_option(message, last["options"], g)
    if i is None:
        return None
    o = last["options"][i]
    note = f"You picked option {i + 1}: {o['label']}."
    if "rephrase" in o:
        return FollowUp(o["rephrase"], rule="option", note=note)
    return FollowUp(last["standalone"], metric=o["metric"], rule="option", note=note)


def _carry_over(msg: _Message, last: dict[str, Any], g: Any, idx: Any) -> FollowUp | None:
    """Rules 2b and 2c on an answered question: the rewrite, if it parses back to exactly the
    intended slots; else None."""
    prev = last["standalone"]
    choice = last.get("metric_choice")
    ps = parse(prev, g, idx, choice)
    if ps is None:
        return None
    ms = msg.slots
    if msg.is_slot_shaped:
        new = change_slots(prev, ps, msg.text, ms)
        if new and recheck(new, g, idx, _want_slots(ps, ms), choice):
            return FollowUp(new, metric=choice, rule="slot", note=_said(
                "Carried over your last question", prev, ms, msg.text))
        return None
    if msg.metric_span and (ps.metric or ps.ambiguous):
        new = change_metric(prev, ps, msg.text, msg.metric_span)
        want = expected_key([(m.column, m.value) for m in ps.values], ps.time_kind,
                            ps.time, ms.metric, ms.ambiguous)
        if new and recheck(new, g, idx, want, None):
            return FollowUp(new, rule="metric", note=f'Carried over your last question '
                            f'("{prev}") with the measure changed.')
    return None


def rewrite(message: str, last: dict[str, Any] | None, g: Any, idx: Any) -> FollowUp:
    """Apply rules 2a to 2d. ``last``: the thread's last stored turn, or None."""
    if not last or not last.get("standalone"):
        return FollowUp(message)
    prev, status = last["standalone"], last.get("status")
    if status in ("clarify", "not_understood") and last.get("options"):
        picked = _picked_option(message, last, g)
        if picked is not None:
            return picked
    ms = parse(message, g, idx)
    if ms is None:
        return FollowUp(message)
    msg = _Message(message, ms, slot_shaped(message, ms), metric_shaped(message, ms))
    if status == "answered" and (msg.is_slot_shaped or msg.metric_span):
        carried = _carry_over(msg, last, g, idx)
        if carried is not None:
            return carried
    looks = bool(CUE_RE.match(message)) and ms.metric is None and ms.ambiguous is None
    if msg.is_slot_shaped or msg.metric_span or looks:
        return cannot(message, prev)
    return FollowUp(message)


def _want_slots(ps: Slots, ms: Slots) -> tuple[Any, ...]:
    """What the 2b rewrite must contain: the last question's slots with the message's in."""
    want = [(m.column, m.value) for m in ps.values]
    for m in ms.values:
        same = [i for i, (c, _) in enumerate(want) if c == m.column]
        if same:
            want[same[0]] = (m.column, m.value)
        else:
            want.append((m.column, m.value))
    kind, time = (ms.time_kind, ms.time) if ms.time else (ps.time_kind, ps.time)
    return expected_key(want, kind, time, ps.metric, ps.ambiguous)


def _said(lead: str, prev: str, ms: Slots, message: str) -> str:
    parts = [f"{m.label} {m.value}" for m in ms.values] + (
        [f"the period '{ms.time}'"] if ms.time else [])
    return f'{lead} ("{prev}") with {" and ".join(parts)} from your message.'
