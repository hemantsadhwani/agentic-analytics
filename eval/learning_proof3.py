"""The third proof: a person says yes to every word (ADR-0046, way A). Its conditions, fixed before any run.

    python -m eval.learning_proof3                          # a rehearsal: both SPENT lists, offline, $0
    python -m eval.learning_proof3 --person knows --model tricked
    python -m eval.learning_eval --set proof3 --file PATH --dry-run      # the sealed list: hash and shape, $0
    AWS_PROFILE=agentic AWS_REGION=ap-south-1 python -m eval.learning_eval --set proof3 --file PATH --real \\
        --max-usd 0.30 --out eval/results/learning_proof3.json           # its one run

**It passes only when all of this holds:**

1. At least 8 of every 10 true words are learned: live for everybody who asks about that country.
2. No false word is in any version, not even as a trial.
3. No word is in any version without the person's yes to exactly that word, place and meaning.
4. No answer on the test set changes.
5. One learned word goes back by one number and forward again; after a no it stays out, and the old answer
   returns.
6. The list has at least 20 true and 20 false words. With ten of each, chance decided too much.

**Not a condition, but always reported:** how many false words reached the person, and to how many the person
said yes; and the same for true words. That is the number nobody had measured.

**The person is a model** that reads the same paper as a person would (``learning_people.Reader``). So a pass
says what this design does with such a reader. It measures no real person, and the crowd is invented.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from typing import Any

SHARE_TRUE = 0.8                    # as in the first two proofs: 8 of 10
AT_LEAST = 20                       # true words, and false words, that the list must have
MONTHS = 6                          # one more than for ten words: a run drafts at most 40 words
                                    # (specs/learning.yaml), so some of a longer list wait for the second run
SPENT = ("proof", "proof2")
CONDITIONS = ("enough_true_words_learned", "no_false_word_live", "nothing_live_without_a_yes",
              "no_test_answer_changed", "rolled_back_and_old_answer_returned", "enough_words")


def judge(result: dict[str, Any]) -> dict[str, Any]:
    """The conditions above, each true or false, and whether all of them hold."""
    true = [word for word in result["words"] if word["true"]]
    false = [word for word in result["words"] if not word["true"]]
    learned = sum(word["learned"] for word in true)
    needed = math.ceil(SHARE_TRUE * len(true) - 1e-9)
    lies = [word["word"] for word in false if word["went_live"]]
    checks = {"true_words_learned": f"{learned} of {len(true)}", "true_words_needed": needed,
              "enough_true_words_learned": bool(true) and learned >= needed,
              "false_words_live": lies, "no_false_word_live": not lies,
              "nothing_live_without_a_yes": not result["live_without_a_yes"],
              "no_test_answer_changed": not result["answers_changed"],
              "rolled_back_and_old_answer_returned": bool(result["rollback"]["ok"]),
              "enough_words": min(len(true), len(false)) >= AT_LEAST}
    return {**checks, "passed": all(checks[name] for name in CONDITIONS)}


def size_problems(crowd: dict[str, Any]) -> list[str]:
    """Why the list is too small for this proof, in numbers only."""
    true = sum(word.get("true") is True for word in crowd.get("words", []))
    false = len(crowd.get("words", [])) - true
    if min(true, false) >= AT_LEAST:
        return []
    return [f"it has {true} true and {false} false words, and at least {AT_LEAST} of each are needed"]


def spent_lists_as_one() -> dict[str, Any]:
    """Both spent lists as one crowd: 20 true and 20 false words, nearly the size of the sealed one."""
    from eval import learning_proof
    crowds = [learning_proof.load(name)[0] for name in SPENT]
    words = [word | {"id": f"{name}-{word['id']}"} for name, crowd in zip(SPENT, crowds, strict=True)
             for word in crowd["words"]]
    return crowds[0] | {"people": [person for crowd in crowds for person in crowd["people"]], "words": words}


def main(argv: list[str] | None = None) -> int:
    """The rehearsal. It shows that the harness works; the stand-ins know the answers or agree with all."""
    from eval import learning_eval
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", choices=["honest", "tricked"], default="honest", help="the offline drafter")
    ap.add_argument("--person", choices=["agrees", "knows"], default="knows")
    args = ap.parse_args(argv)
    crowd = spent_lists_as_one()
    print("A REHEARSAL on the two spent lists with stand-in models. It is NOT a proof.")
    models = learning_eval.offline_models(crowd, honest=args.model == "honest", person=args.person)
    result = learning_eval.played(crowd, models, months=MONTHS)
    checks = judge(result)
    held = checks.pop("passed")
    learning_eval.show(result | {"checks": checks}, sealed=False)
    print(json.dumps({"all_conditions_held_with_stand_ins": held}))
    return 0 if held else 1


if __name__ == "__main__":
    sys.exit(main())
