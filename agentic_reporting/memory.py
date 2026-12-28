"""What the bot remembers for one user: only what that user asked it to (ADR-0022).

    "remember that MTB means Mountain Bikes"     → a saved term, checked first
    "What were sales of MTB in 2013?"            → "What were sales of Mountain Bikes in 2013?"
    "what do you remember?" · "forget MTB" · "forget everything" (then "yes")

**A saved term** is a personal word for one thing the shared vocabulary already knows: one
value ("Mountain Bikes") or one governed metric ("gross margin percent"). Code checks it at
save time:

* the target must resolve, alone, to exactly one value (``idx.match``) or one metric (``link``);
* the phrase must be **new** (none of its words means anything in the shared vocabulary), or
  a word the vocabulary lists as **ambiguous** ("margin") with the target one of its options.
  That is how a user settles "margin" once.
* A word that already has one shared meaning ("sales", "Germany") cannot be redefined: a
  personal meaning for a shared word would make two users' numbers disagree.

**Applying terms** happens before anything else: each saved phrase in the message (whole
words, any case, longest first) is replaced by its target's text, and the user is told.

Memory is written **only by an explicit message**. Nothing is learned from behaviour.
Every item is stored under the user's own owner (ADR-0019), so no one else's terms apply.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Any

from agentic_reporting.followup import FILLER
from agentic_reporting.forecast_chat import is_forecast_question
from agentic_reporting.schema_graph import GENERIC, STOP, TABLE_PREFIXES, TIME_WORDS, link, tokens
from agentic_reporting.values import ValueIndex, norm

TERM = "term"                # store kind of a saved term; key = the phrase, lower case
MAX_TERMS = 100
MAX_PHRASE_WORDS = 4
_WORD = re.compile(r"[A-Za-z0-9]+")
_QUOTES = "\"'“”‘’`"

REMEMBER_RES = [
    re.compile(r"^\s*remember\s*(?:that\s+|:\s*)?(?P<phrase>.+?)\s+(?:means|is|=)\s+"
               r"(?P<target>.+?)\s*[.!]?\s*$", re.I),
    re.compile(r"^\s*remember\s*:?\s*(?P<phrase>[^=]+?)\s*=\s*(?P<target>.+?)\s*[.!]?\s*$", re.I),
    re.compile(r"^\s*when\s+i\s+say\s+(?P<phrase>.+?)\s*,?\s+i\s+mean\s+(?P<target>.+?)\s*[.!]?\s*$",
               re.I),
]
FORGET_ALL_RE = re.compile(r"^\s*forget\s+(?:everything|all)(?:\s+about\s+me)?\s*[.!]?\s*$", re.I)
FORGET_RE = re.compile(r"^\s*forget\s+(?:about\s+|the\s+term\s+)?(?P<phrase>.+?)\s*[.!]?\s*$", re.I)
LIST_RE = re.compile(r"^\s*what\s+do\s+you\s+remember(?:\s+about\s+me)?\s*\??\s*$", re.I)
YES_RE = re.compile(r"^\s*(?:yes|y|1|yes,?\s+forget\s+everything|confirm)\s*[.!]?\s*$", re.I)

FORGET_ALL_ASK = ("This deletes your saved terms, your default scope, your past questions and "
                  "all your other threads. {more}Reply 'yes' to confirm.")
NOT_REACHED = ("One part is not finished: I could not reach the words you explained to me, if there are any. "
               "They are kept with a scrambled code, not your name, and end by themselves after 90 days. "
               "To delete them sooner, say 'forget everything' again later.")


@dataclass
class Command:
    kind: str                         # remember | forget | forget_all | list
    phrase: str = ""
    target: str = ""


def _clean(s: str) -> str:
    return s.strip().strip(_QUOTES).strip()


def past_cases(store: Any, owner: str) -> list[str]:
    """The line about a person's past cases (ADR-0049); no line for a person without one."""
    from agentic_reporting.long_investigation import forget
    count = len(forget.mine(store, owner))
    if not count:
        return []
    return [f"Past cases from your long investigations: {count}{'+' if count == 200 else ''}. "
            "They help later questions, for people who may read the same data."]


def forget_all_ask(*, words: bool, cases: bool) -> str:
    """The question before "forget everything": it names learned words (ADR-0046) and past cases
    (ADR-0049) only where this deployment keeps them."""
    more = "It also deletes the words you explained to me. " if words else ""
    more += "It also deletes your past cases. " if cases else ""
    return FORGET_ALL_ASK.format(more=more)


def parse_command(message: str) -> Command | None:
    """A memory command, or None for an ordinary question. Regexes, no model."""
    if LIST_RE.match(message):
        return Command("list")
    if FORGET_ALL_RE.match(message):
        return Command("forget_all")
    for rx in REMEMBER_RES:
        if m := rx.match(message):
            return Command("remember", _clean(m.group("phrase")), _clean(m.group("target")))
    if m := FORGET_RE.match(message):
        return Command("forget", _clean(m.group("phrase")))
    return None


def phrase_key(phrase: str) -> str:
    """"MTB" → "mtb"; "the Big  one" → "the big one". The term's store key and id."""
    return " ".join(w.lower() for w in _WORD.findall(phrase))


# --- the shared vocabulary ---------------------------------------------------------------

_VOCAB: dict[int, set[str]] = {}


def governed_words(g: Any) -> set[str]:
    """Word stems with a governed meaning: metric, table and column words, ambiguous and time words."""
    words = set(TIME_WORDS)
    for _, d in g.nodes(data=True):
        if d["kind"] == "metric":
            for p in [d["name"].replace("_", " "), d["label"], *d["synonyms"]]:
                words |= set(tokens(p))
        elif d["kind"] in ("table", "column"):
            words |= set(tokens(d["name"])) - GENERIC - TABLE_PREFIXES
    for a in g.graph.get("ambiguous", []):
        for p in a["phrases"]:
            words |= set(tokens(p))
    return words


def shared_words(g: Any, idx: Any) -> set[str]:
    """Every word stem that already means something to everyone: value words, metric words,
    table and column words, time words. A new personal phrase may use none of them."""
    key = id(idx)
    if key not in _VOCAB:
        _VOCAB[key] = governed_words(g) | {w for k in idx.lookup for w in k}
    return _VOCAB[key]


def resolve_target(target: str, g: Any, idx: Any) -> dict[str, Any] | None:
    """What the target means, alone: exactly one value, or exactly one metric. Else None."""
    words = norm(target)
    if not words:
        return None
    ms = idx.match(target)
    if len(ms) == 1 and ms[0].start == 0 and ms[0].end == len(words):
        m = ms[0]
        return {"kind": "value", "text": m.value, "column": m.column, "label": m.label}
    if ms:
        return None
    lr = link(target, g)
    if (lr.metrics and not lr.clarify and not lr.unexplained
            and all(k.startswith("metric:") for k in lr.evidence)):
        name = lr.metrics[0]
        return {"kind": "metric", "text": " ".join(target.split()), "metric": name,
                "label": lr.metric_definitions[name]["label"]}
    return None


def suggestions(target: str, g: Any, idx: Any) -> list[str]:
    out = [f"{s['value']} ({s['label']})" for s in idx.suggest(target, n=3)]
    names = {p: d["label"] for _, d in g.nodes(data=True) if d["kind"] == "metric"
             for p in d["synonyms"]}
    out += [f"{p} ({names[p]})" for p in difflib.get_close_matches(target.lower(), list(names),
                                                                    n=3, cutoff=0.6)]
    return out


def shared_meaning(phrase: str, g: Any, idx: Any) -> str | None:
    """What the phrase already means to everyone, in words, or None if it is new."""
    if (r := resolve_target(phrase, g, idx)) is not None:
        return f"{r['text']} ({r['label']})" if r["kind"] == "value" else r["label"]
    used = [w for w in norm(phrase) if w in shared_words(g, idx)]
    if used:
        return f"the word{'s' if len(used) > 1 else ''} {', '.join(repr(w) for w in used)} " \
               "in the shared vocabulary"
    if is_forecast_question(phrase):
        return "a forecast question"
    return None


def ambiguous_options(phrase: str, g: Any) -> list[str] | None:
    key = phrase_key(phrase)
    for a in g.graph.get("ambiguous", []):
        if key in (phrase_key(p) for p in a["phrases"]):
            return list(a["options"])
    return None


# --- commands ----------------------------------------------------------------------------

def save_term(store: Any, owner: str, term: Command, knowledge: tuple[Any, ValueIndex],
              at: str) -> tuple[bool, str]:
    """Check and save one term (a remember command's phrase and target) against the schema
    graph and value index in ``knowledge``. Returns (saved, the sentence to show the user)."""
    phrase, target = term.phrase, term.target
    g, idx = knowledge
    key = phrase_key(phrase)
    n = len(key.split())
    if not 1 <= n <= MAX_PHRASE_WORDS:
        return False, f"A saved phrase is 1 to {MAX_PHRASE_WORDS} words; '{phrase}' is {n}."
    if not set(key.split()) - STOP - FILLER:
        return False, f"'{phrase}' is only common words; pick a word of your own, such as MTB."
    t = resolve_target(target, g, idx)
    if t is None:
        close = suggestions(target, g, idx)
        return False, (f"'{target}' is not one known value or one measure, so I did not save "
                       "it." + (f" Closest: {'; '.join(close)}." if close else ""))
    options = ambiguous_options(phrase, g)
    settles = options is not None
    if settles:
        if t["kind"] != "metric" or t["metric"] not in options:
            labels = " or ".join(g.nodes[f"metric:{o}"]["label"] for o in options)
            return False, f"'{phrase}' can only be settled as one of: {labels}."
    elif (meaning := shared_meaning(phrase, g, idx)) is not None:
        return False, (f"'{phrase}' already means {meaning} for everyone. A personal meaning "
                       "for a shared word would make two users' numbers disagree, so I will "
                       "not change it. Pick a new word, such as an abbreviation.")
    have = store.query(owner, TERM, limit=MAX_TERMS + 1)
    if len(have) >= MAX_TERMS and all(k != key for k, _ in have):
        return False, f"You have {MAX_TERMS} saved terms, the most I keep. Forget one first."
    store.put(owner, TERM, key, {"phrase": " ".join(phrase.split()), "target": t["text"],
                                 "kind": t["kind"], "column": t.get("column"),
                                 "metric": t.get("metric"), "label": t["label"],
                                 "settles": settles, "created_at": at})
    return True, (f"Saved: when you say '{phrase}' I will read '{t['text']}' ({t['label']}). "
                  "I show this each time I use it. Say 'forget " + phrase + "' to remove it.")


def forget_term(store: Any, owner: str, phrase: str) -> str:
    key = phrase_key(phrase)
    if key and store.delete(owner, TERM, key):
        return f"Forgotten: '{phrase}'."
    return f"You have no saved term '{phrase}'. Ask 'what do you remember?' to see your terms."


def terms(store: Any, owner: str) -> list[tuple[str, dict[str, Any]]]:
    return store.query(owner, TERM, newest_first=False, limit=MAX_TERMS)


def apply_terms(store: Any, owner: str, message: str, g: Any
                ) -> tuple[str, list[str], list[str]]:
    """Replace the user's saved phrases in ``message``. Returns (text, rewrites, ids used).

    A term that settles an ambiguous word ("margin") is used only where that word is
    still ambiguous, so "gross margin" is never touched."""
    saved = terms(store, owner)
    if not saved:
        return message, [], []
    clarify = link(message, g).clarify
    live = [(k, b) for k, b in saved
            if not b.get("settles") or (clarify and phrase_key(clarify["phrase"]) == k)]
    live.sort(key=lambda kb: -len(kb[0].split()))           # longest first
    if not live:
        return message, [], []
    pats = [r"[\s\-]+".join(re.escape(w) for w in k.split()) for k, _ in live]
    rx = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(f"(?P<t{i}>{p})" for i, p in
                                                      enumerate(pats)) + r")(?![A-Za-z0-9])",
                    re.I)
    used: list[int] = []

    def swap(m: re.Match) -> str:
        i = int(next(k for k, v in m.groupdict().items() if v is not None)[1:])
        if i not in used:
            used.append(i)
        return live[i][1]["target"]

    text = rx.sub(swap, message)
    notes = [f"Used your saved term: {live[i][1]['phrase']} = {live[i][1]['target']}"
             for i in used]
    return text, notes, [f"term:{live[i][0]}" for i in used]
