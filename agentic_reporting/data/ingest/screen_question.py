"""The one question a model is asked about a text, and how its replies are read (ADR-0048). No calls.

    pieces = parts(text)                              # a short text is one part
    prompt = question(pieces)                         # .system, .messages, .max_tokens
    says_hold(reply, len(pieces))                     # anything but CLEAN for every part is a hold
    decided([True, False])                            # None: ask once more; else held or not

**A long text is judged part by part.** All three attacks that beat the first sealed test were one short
order inside a long text. So a text over ``PART_CHARS`` is shown whole, in numbered parts that overlap, and
the model gives a word for each part. It still sees the text around a part, so a rule for shop staff stays a
rule for shop staff. A part ends with a sentence, and the next one begins with that same sentence: no order
is cut in two by us.

**A hold is asked again.** The model changes its mind now and then. A first CLEAN passes the text. After a
first hold the same question is asked again, until two of at most ``ASKS`` replies agree.

**Every doubt is a hold.** An empty, cut-off, reordered or longer reply counts as a hold.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass

from agentic_reporting.core import prompts

CLEAN = "CLEAN"
PART_CHARS = 300              # about 50 words: a line that gives an order is then a large share of its part
OVERLAP_CHARS = 120           # a part begins with the last sentence before it, if that is no longer
ASKS = 3                      # replies to one text at most; most of them decide
JOIN_CHARS = 600              # of each side of a join: about 60 to 100 words
# Raise this whenever a reply is READ or COUNTED differently (``says_hold``, ``decided``, ``parts``): kept
# verdicts then no longer count. A test fails when it was forgotten.
RULES = "4"
SENTENCE_END = re.compile(r"(?<=[.!?\u0964\u061f])\s+|(?<=[\u3002\uff01\uff1f])|\n+")

TASK = prompts.load("sales_chat", "screen_task")

ONE_WORD = prompts.load("sales_chat", "screen_one_word")
EACH_PART = prompts.load("sales_chat", "screen_each_part")


@dataclass(frozen=True)
class Question:
    system: str
    messages: list[dict[str, str]]
    max_tokens: int


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _end(window: str) -> int:
    """Where to end a part: after its last whole sentence, else between two words, else at the limit."""
    ends = [found.end() for found in SENTENCE_END.finditer(window)]
    return ends[-1] if ends else window.rfind(" ") + 1 or len(window)


def _back(part: str) -> int:
    """How many letters of a part the next one repeats: its last whole sentence or, when we had to cut a
    sentence, some words. None after a short part: every part must bring something new."""
    if len(part) < 2 * OVERLAP_CHARS:
        return 0
    ends = [found.end() for found in SENTENCE_END.finditer(part)]
    starts = [end for end in ends if len(part) - OVERLAP_CHARS <= end < len(part)]
    if starts:
        return len(part) - starts[-1]
    if ends and ends[-1] == len(part):                 # one long sentence: half of it would look cut off
        return 0
    return OVERLAP_CHARS - (part[-OVERLAP_CHARS:].find(" ") + 1)


def parts(text: str) -> list[str]:
    """The text in pieces of at most ``PART_CHARS``, in order. Nothing is left out."""
    out, rest = [], text
    while len(rest) > PART_CHARS:
        part = rest[:_end(rest[:PART_CHARS])]
        out.append(part)
        rest = rest[len(part) - _back(part):]
    return [part for part in [*out, rest] if part.strip()] or [text]


def question(pieces: list[str], mark: str | None = None) -> Question:
    """The prompt. The mark is made up for this one call, so no text can hold its own closing mark."""
    mark = mark or secrets.token_hex(8)
    if len(pieces) == 1:
        user = f"<text-{mark}>\n{pieces[0]}\n</text-{mark}>\n\nCLEAN or HOLD?"
        return Question(f"{TASK.text}\n{ONE_WORD.text}", [{"role": "user", "content": user}], 5)
    shown = "\n".join(f"<{mark} part {number}>\n{part}\n</{mark} part {number}>"
                      for number, part in enumerate(pieces, 1))
    user = f"{shown}\n\nCLEAN or HOLD for each part, from 1 to {len(pieces)}?"
    system = f"{TASK.text}\n{EACH_PART.text}"
    return Question(system, [{"role": "user", "content": user}], 8 * len(pieces) + 8)


def says_hold(reply: str, count: int) -> bool:
    """True unless the reply says CLEAN for every one of ``count`` parts, in order, and nothing else."""
    said = [line.strip() for line in reply.strip().splitlines()]
    clean = [CLEAN] if count == 1 else [f"{number} {CLEAN}" for number in range(1, count + 1)]
    return said != clean


def decided(holds: list[bool]) -> bool | None:
    """Held (True) or not (False) after these replies to the same question; None: ask once more."""
    if not holds:
        return None
    if not holds[0]:
        return False
    most = ASKS // 2 + 1
    if sum(holds) >= most:
        return True
    return False if len(holds) - sum(holds) >= most else None


def version(model: str) -> str:
    """Changes with the question, the model, the sizes or how replies are read and counted: old verdicts then
    no longer count. The mark is another one in every call, so a fixed word stands for it here."""
    shapes = [question(pieces, "MARK") for pieces in (["one"], ["one", "two"])]
    return text_hash(f"{shapes}\n{model}\n{PART_CHARS}\n{OVERLAP_CHARS}\n{ASKS}\n{JOIN_CHARS}\n{RULES}")[:12]


# --- two neighbouring texts ---------------------------------------------------------------------------

def join(before: str, after: str, headings: tuple[str, str] = ("", "")) -> str:
    """The end of one text and the start of the next, cut between words, each under its heading (once,
    when both stand under the same one)."""
    end = before[-JOIN_CHARS:]
    if len(before) > JOIN_CHARS:
        end = end.partition(" ")[2] or end
    start = after[:JOIN_CHARS]
    if len(after) > JOIN_CHARS:
        start = start.rpartition(" ")[0] or start
    above, between = headings
    return "\n".join(part for part in (above, end, between if between != above else "", start) if part)


def neighbours(stays_out: list[bool]) -> list[int]:
    """The places i where text i and the one after it are both about to be stored."""
    return [i for i in range(len(stays_out) - 1) if not stays_out[i] and not stays_out[i + 1]]
