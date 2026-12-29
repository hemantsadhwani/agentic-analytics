"""The release gate: may this release go to prod? Asked by "Promote to prod" before anything is applied.

    python -m eval.release_gate --release release-abc1234 --last release-9f8e7d6 \\
        --store s3://aref-dev-artifacts-<account> --publish s3://aref-prod-artifacts-<account>
    python -m eval.release_gate --fake                    # CI: every question on the offline models, $0

1. It reads the release's record (``release.json``) and that of ``--last``, the release that prod runs now.
2. Only the agents whose prompts, models, skills or specs differ are measured
   (``release_record.agents_to_measure``). Every other agent keeps its last score. An unchanged release
   measures nothing and costs nothing.
3. Each measured agent answers its own questions (``agents/<agent>/evals/gate.json``) on the product's real
   models. With ``REPLY_STORE`` a reply that was paid once is read back, so a second try costs nothing.
4. ``releases/<sha7>/scores.json`` gets every score. An agent below the pass mark in its ``agent.yaml``
   stops the promotion (exit 1). So does a run that reaches ``--max-usd``: then nothing is written.

A release whose record names no agents was made before this gate. It passes without a test: going back to
it must always be possible. ``--publish`` copies the score history to prod's bucket, for prod's Quality page.

What it does not ask: the graph database, the fine-tuned question reader, pictures. The cost it prints is
the list price of the text models; the embeddings (well under a cent) are not in it.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable
from datetime import UTC, datetime

from agentic_reporting.core import prompts, release_record
from agentic_reporting.core.agent_manifest import load_manifest
from agentic_reporting.core.blobs import open_blobs
from eval import recorded
from eval.gate_questions import Bench, GateError, Problems, ask, load_gate
from eval.gate_records import AgentResult, Releases, Scores
from eval.purse import Purse

MAX_USD = 0.10


def measure(agent: str, release: str, bench: Bench) -> AgentResult:
    """Ask ``agent`` its gate questions."""
    problems = ask(load_gate(agent).questions, bench)
    wrong: Problems = {case: found for case, found in problems.items() if found}
    asked = len(problems)
    return AgentResult(score=(asked - len(wrong)) / asked, pass_mark=_pass_mark(agent), questions=asked,
                       wrong=wrong, measured_at=datetime.now(UTC), measured_in=release)


def gate(releases: Releases, release: str, last: str | None, bench: Bench, purse: Purse) -> Scores | None:
    """The scores of ``release``; None when it is older than the gate. ``GateError`` when nobody can tell."""
    promoting = releases.release(release)
    if promoting is None:
        raise GateError(f"{release} has no release.json in the store")
    if "agents" not in promoting:
        return None
    _same_files(promoting)
    before = releases.release(last) if last else None
    kept = releases.results(last) if last else {}
    here = agents_with_questions(promoting["agents"])
    named = release_record.agents_to_measure(promoting, before,
                                             {agent: result.score for agent, result in kept.items()})
    changed = [agent for agent in named if agent in here]
    print(f"{release} against {last or 'nothing'}: to measure: {', '.join(changed) or 'no agent'}")
    results = {agent: kept[agent].model_copy(update={"pass_mark": _pass_mark(agent)})
               for agent in here if agent not in changed}
    for agent in changed:
        results[agent] = measure(agent, release, bench)
        purse.confirm()
    return Scores(release=release, compared_with=last, gated_at=datetime.now(UTC), agents=results,
                  passed=not below_mark(results), spent_usd=round(purse.spent_usd, 6))


def agents_with_questions(agents: Iterable[str]) -> list[str]:
    """The agents that the gate asks. It says which ones another eval measures."""
    files = {agent: load_gate(agent) for agent in sorted(agents)}
    for agent, file in files.items():
        if file.measured_by:
            print(f"{agent}: not asked here, {file.measured_by} measures it")
    return [agent for agent, file in files.items() if file.questions]


def below_mark(results: dict[str, AgentResult]) -> list[str]:
    """The agents that did not reach their pass mark."""
    return sorted(agent for agent, result in results.items() if result.score < result.pass_mark)


def _same_files(promoting: dict[str, object]) -> None:
    """The questions run on the files that are checked out here, so these must be the release's own."""
    here = release_record.build_record()
    if here != {name: promoting[name] for name in here}:
        raise GateError("the files here are not the release's: check out its commit first")


def _pass_mark(agent: str) -> float:
    return load_manifest(prompts.agent_folder(agent)).eval.pass_mark


def _use_product_models() -> None:
    """The chat's first model writes, as in the deployed product; the planner has its own default."""
    os.environ["LLM_MODEL"] = load_manifest(prompts.agent_folder("sales_chat")).models[0].id


def _show(results: dict[str, AgentResult], release: str) -> None:
    for agent, result in sorted(results.items()):
        came_from = "measured now" if result.measured_in == release else f"kept from {result.measured_in}"
        verdict = "ok  " if result.score >= result.pass_mark else "FAIL"
        print(f"  {verdict} {agent:<14} {result.score:.2f}, pass mark {result.pass_mark:.2f}, "
              f"{result.questions} questions, {came_from}")
        for case, found in result.wrong.items():
            print(f"         {case}: {'; '.join(found)}")


def _gate_release(arguments: argparse.Namespace, bench: Bench, purse: Purse) -> int:
    releases = Releases(open_blobs(arguments.store))
    scores = gate(releases, arguments.release, arguments.last or None, bench, purse)
    if scores is None:
        print(f"RELEASE GATE SKIPPED: {arguments.release} was made before the gate and names no agents")
        return 0
    releases.write(scores)
    _show(scores.agents, scores.release)
    print(f"spent ${purse.spent_usd:.4f} of at most ${purse.max_usd:.2f}")
    if not scores.passed:
        print(f"RELEASE GATE REFUSED: below the pass mark: {', '.join(below_mark(scores.agents))}")
        return 1
    if arguments.publish:
        Releases(open_blobs(arguments.publish)).write_history(releases.history())
    print("RELEASE GATE PASSED")
    return 0


def _check_every_question(bench: Bench) -> int:
    """CI: the questions of every agent, on the offline models. It proves the questions, not a model."""
    agents = agents_with_questions(release_record.build_record()["agents"])
    results = {agent: measure(agent, "local", bench) for agent in agents}
    _show(results, "local")
    print(f"RELEASE GATE QUESTIONS {'FAIL' if below_mark(results) else 'PASS'} (offline models)")
    return 1 if below_mark(results) else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--release", help="the release to promote, release-<sha7>")
    parser.add_argument("--last", default="", help="the release prod runs now; empty: not known, measure all")
    parser.add_argument("--store", help="where releases/ is: s3://<dev's artifacts bucket> or file:///folder")
    parser.add_argument("--publish", help="a second store that gets the score history")
    parser.add_argument("--max-usd", type=float, default=MAX_USD)
    parser.add_argument("--fake", action="store_true", help="offline models, $0")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Gate one release, or with ``--fake`` alone check every question; 0 = go on, 1 = do not promote."""
    parser = _parser()
    arguments = parser.parse_args(argv)
    if arguments.release and not arguments.store:
        parser.error("--release needs --store")
    if not arguments.release and not arguments.fake:
        parser.error("name a --release, or check the questions with --fake")
    if not arguments.fake:
        _use_product_models()
    bench, purse = Bench(fake=arguments.fake), Purse(arguments.max_usd)
    try:
        with recorded.metered(purse.pay_for):
            if arguments.release:
                return _gate_release(arguments, bench, purse)
            return _check_every_question(bench)
    except GateError as error:
        print(f"RELEASE GATE REFUSED: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(recorded.run(main))
