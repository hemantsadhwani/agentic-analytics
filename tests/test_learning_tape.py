"""An interrupted run goes on: no paid question and no word of the owner is asked twice (ADR-0046)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from agentic_reporting.providers.base import LLMResponse
from eval import learning_eval, learning_proof, learning_real
from eval.learning_crowd import Counted, Models, PatientEmbedder, ServiceAway
from eval.learning_tape import NotTheSamePlay, Tape, TapedEmbedder, TapedModel


class Typed(BaseModel):
    text: str


class Model:
    """Counts what it is really asked. An answer says which call it was, so a second one would differ."""

    name, model = "fake", "a-model"

    def __init__(self) -> None:
        self.asked: list[str] = []

    def complete(self, **call) -> LLMResponse:
        question = call["messages"][0]["content"]
        self.asked.append(question)
        if question == "bad":
            raise ValueError("it did not fit the type, twice")
        said = Typed(text=f"{question} {len(self.asked)}")
        return LLMResponse(text=said.text, parsed=said if call.get("schema") else None, provider="fake",
                           model=self.model, input_tokens=1, output_tokens=1, cost_usd=0.1,
                           structured_mode="native")


def put(model, question: str, schema=Typed):
    return model.complete(system="s", messages=[{"role": "user", "content": question}], max_tokens=5,
                          schema=schema)


def test_a_kept_reply_is_given_again_with_its_type_its_cost_and_its_order(tmp_path):
    file, model = tmp_path / "replies.jsonl", Model()
    first = TapedModel(model, Tape(file), "chat")
    before = [put(first, "a"), put(first, "a"), put(first, "b", None)]
    with pytest.raises(ValueError, match="fit the type"):
        put(first, "bad")
    again = Counted(TapedModel(model, Tape(file, go_on=True), "chat"), lambda: 1.0, remember=False)
    assert [put(again, "a"), put(again, "a"), put(again, "b", None)] == before
    assert isinstance(before[0].parsed, Typed) and before[0] != before[1]
    with pytest.raises(ValueError, match="fit the type"):                       # paid too, so kept too
        put(again, "bad")
    assert model.asked == ["a", "a", "b", "bad"] and again.spent == pytest.approx(0.3)      # the cap sees it
    assert put(again, "c").parsed.text == "c 5" and len(file.read_text("utf-8").splitlines()) == 5


def test_a_reply_that_was_cut_off_is_asked_again_and_only_that_one(tmp_path):
    file, model = tmp_path / "replies.jsonl", Model()
    first = TapedModel(model, Tape(file), "chat")
    put(first, "a"), put(first, "b")
    file.write_text(file.read_text("utf-8")[:-20], "utf-8", newline="\n")
    again = TapedModel(model, Tape(file, go_on=True), "chat")
    put(again, "a"), put(again, "b")
    assert model.asked == ["a", "b", "b"]
    assert [json.loads(line) for line in file.read_text("utf-8").splitlines()]


@pytest.mark.parametrize(("role", "question"), [("chat", "other"), ("drafter", "a")])
def test_another_play_stops_before_anything_is_paid(tmp_path, role, question):
    file, model = tmp_path / "replies.jsonl", Model()
    put(TapedModel(model, Tape(file), "chat"), "a")
    with pytest.raises(NotTheSamePlay, match="Nothing was paid now"):
        put(TapedModel(model, Tape(file, go_on=True), role), question)
    assert model.asked == ["a"]


def test_the_vectors_are_kept_too(tmp_path):
    asked = []

    class Embedder:
        model_id, dim = "e", 2

        def embed_with_cost(self, texts, kind):
            asked.append(texts)
            return [[0.1, 1 / 3] for _ in texts], 0.01
    file = tmp_path / "replies.jsonl"
    for go_on in (False, True):
        embedder = PatientEmbedder(TapedEmbedder(Embedder(), Tape(file, go_on)))
        assert embedder.embed(["x"], kind="query") == [[0.1, 1 / 3]]
        assert (embedder.cost_usd, embedder.dim) == (0.01, 2)
    assert asked == [["x"]]


def test_a_new_run_starts_an_empty_file_and_going_on_needs_one(tmp_path):
    file = tmp_path / "replies.jsonl"
    with pytest.raises(SystemExit, match="is not there"):
        Tape(file, go_on=True)
    file.write_text("old\n", "utf-8")
    Tape(file)
    assert file.read_text("utf-8") == ""


# --- the run ----------------------------------------------------------------------------------------------

class Person:
    """In place of the owner's page: keeps nothing, so a second question about a month would show."""

    name = "the owner"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def end(self, phase: str) -> None:
        self.ended = phase


@pytest.fixture
def run(tmp_path, monkeypatch):
    """The third proof's one run with a short play: five questions, and a stop at the third if told so."""
    told = SimpleNamespace(stop=None, model=Model(), person=Person(), out=tmp_path / "result.json")
    monkeypatch.setattr(learning_proof, "RESULTS", tmp_path)
    monkeypatch.setattr(learning_proof, "check_sign_in", lambda: None)
    monkeypatch.setattr(learning_proof, "refuse_changed_code", lambda: None)
    monkeypatch.setattr(learning_real, "refuse_a_random_order", lambda: None)
    monkeypatch.setattr(learning_real, "Owner", Person)

    def models(args, tape):
        chat = Counted(TapedModel(told.model, tape, "chat"), lambda: args.max_usd)
        return learning_real.RealModels(Models(chat, None, person=told.person),
                                        lambda: (chat.spent, chat.calls), lambda: None, lambda: None)

    def played(crowd, models, save, months):
        for number in range(5):
            if number == 3 and told.stop:
                raise told.stop
            put(models.chat, f"question {number}")
            save({"months": [number], "answers": [], "words": ["which are true"]})
        return {"words": [], "live_without_a_yes": [], "answers_changed": [], "rollback": {"ok": True}}
    told.person.times = lambda: []
    monkeypatch.setattr(learning_real, "real_models", models)
    monkeypatch.setattr(learning_eval, "played", played)

    def start(*more: str) -> int:
        args = learning_eval._arguments(["--set", "proof3", "--real", "--max-usd", "1", "--out",
                                         str(told.out), *more])
        about = {"crowd": "proof3", "crowd_sha256": "h", **learning_proof.commit()}
        return learning_real.run_real(args, {}, about)
    told.start = start
    return told


def as_if_killed(run) -> None:
    """A process that dies writes no end: the notes stay as they were before."""
    once = learning_proof.once_file("proof3")
    once.write_text(once.read_text("utf-8").splitlines()[0] + "\n", "utf-8")
    run.out.write_text(json.dumps(json.loads(run.out.read_text("utf-8")) | {"outcome": "running"}), "utf-8")


@pytest.mark.parametrize(("stop", "killed"), [(KeyboardInterrupt(), False), (ServiceAway("throttled"), False),
                                              (KeyboardInterrupt(), True)])
def test_an_interrupted_run_goes_on_and_asks_nothing_twice(run, stop, killed, capsys):
    run.stop = stop
    assert run.start() == 3
    held = json.loads(run.out.read_text("utf-8"))
    assert (held["outcome"], held["may_go_on"], held["may_be_repeated"]) == ("no result", True, False)
    assert "words" not in held and run.person.ended == "stopped"
    if killed:
        as_if_killed(run)
    with pytest.raises(SystemExit, match="only go on, with --continue"):              # never from the start
        run.start()
    run.stop = None
    assert run.start("--continue") == 2                     # an empty list of words does not pass
    assert run.model.asked == [f"question {number}" for number in range(5)]
    assert json.loads(run.out.read_text("utf-8"))["cost_usd"] == pytest.approx(0.5)
    assert run.person.ended == "finished"
    shown = capsys.readouterr().out.lower()
    assert "failed" not in shown and "true" not in shown and "false" not in shown
    for more in ([], ["--continue"]):
        with pytest.raises(SystemExit, match="run already|no interrupted run"):
            run.start(*more)


def test_a_run_stopped_at_its_cap_may_not_go_on(run):
    run.stop = SystemExit("stopped at the spending cap: $0.3")
    assert run.start() == 3
    for more in ([], ["--continue"]):
        with pytest.raises(SystemExit, match="run already|no interrupted run"):
            run.start(*more)


@pytest.mark.parametrize(("more", "differs"), [(["--max-usd", "2"], "max_usd differs"),
                                               ([], "the code differs")])
def test_it_goes_on_only_as_the_same_run(run, monkeypatch, more, differs):
    run.stop = KeyboardInterrupt()
    run.start()
    if not more:
        checks = iter([True, False])                        # the list's own check, then the result file's
        monkeypatch.setattr(learning_proof, "_same_code", lambda before: next(checks))
    with pytest.raises(SystemExit, match=differs):
        run.start("--continue", *more)
    assert len(run.model.asked) == 3


# --- who answers --------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("typed", "person"), [
    ("--set dev", "agrees"), ("--set dev --person knows", "knows"), ("--set dev --real", "reader"),
    ("--set dev --real --person owner", "owner"), ("--set proof4 --real", "owner")])
def test_who_answers_when_nobody_is_named(typed, person):
    assert learning_eval._arguments(typed.split()).person == person


@pytest.mark.parametrize("typed", ["--set proof4 --real --person reader", "--set dev --real --person knows",
                                   "--set dev --person owner"])
def test_a_person_who_may_not_answer_here_is_refused(typed, capsys):
    with pytest.raises(SystemExit):
        learning_eval._arguments(typed.split())
    assert "not possible here" in capsys.readouterr().err
