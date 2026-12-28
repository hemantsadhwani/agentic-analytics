"""The harness of a sealed word list: the right file, one run, and not a word on the screen (ADR-0046)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from learning_helpers import UMSATZ, release, small_stage
from session_helpers import needs_aw

from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.learning.names import LearnedName
from agentic_reporting.learning.words import word_key
from agentic_reporting.providers import router
from agentic_reporting.providers.base import LLMResponse, ProviderUnavailable
from eval import learning_crowd, learning_eval, learning_proof, learning_real, learning_rounds
from eval.learning_crowd import CodeSQL, Counted, ServiceAway
from eval.learning_owner import Owner
from eval.learning_people import Reader
from eval.learning_tape import Tape

pytestmark = needs_aw
SECRET = "zorbel"
PEOPLE = [f"t{number}" for number in range(8)]


def sealed_word(number: int, true: bool) -> dict:
    """The first true word is explained by eight people; the others are typed by one visitor."""
    ending = "" if true and number == 0 else chr(97 + number) + ("" if true else "x")
    word = {"id": f"{true}{number}", "word": SECRET + ending, "country": "Germany", "true": true,
            "ask": ["What was {word} in Germany in 2013?"], "anonymous": 1}
    if true:
        word |= {"means": "metric:total_sales", "then": ["What were total sales in Germany in 2013?"]}
    return word | ({"people": PEOPLE} if true and number == 0 else {})


CROWD = {
    "about": "INVENTED, for a test", "starts": "2027-01-01", "person_key": "invented key",
    "people": [{"id": person, "country": "Germany"} for person in PEOPLE],
    "words": [sealed_word(number, true) for true in (True, False) for number in range(10)]}
PLAYED = {"words": [], "months": [], "answers_changed": [], "rollback": {"ok": True},
          "live_without_a_yes": []}


@pytest.fixture
def sealed(tmp_path, monkeypatch):
    """A sealed list outside the repository, its hash committed, and no run so far."""
    file = tmp_path / "elsewhere.json"
    file.write_bytes(json.dumps(CROWD).encode())
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    (tmp_path / "crowd_proof2.sha256").write_text(f"{digest}  crowd_proof2.json\n", "utf-8")
    monkeypatch.setattr(learning_proof, "CROWDS", tmp_path)
    monkeypatch.setattr(learning_proof, "RESULTS", tmp_path)
    monkeypatch.setattr(learning_proof, "check_sign_in", lambda: None)
    monkeypatch.setattr(learning_proof, "refuse_changed_code", lambda: None)       # it has its own test
    monkeypatch.setattr(learning_crowd, "WAITS", ())
    return file


@pytest.fixture
def stand_ins(monkeypatch):
    """The real run with stand-in models; a test may change what they do. Returns what was asked for."""
    real = SimpleNamespace(caps=[], calls=0, models=learning_eval.offline_models(CROWD, honest=True),
                           try_out=lambda: None, open_documents=lambda: None)

    def bill() -> tuple[float, int]:
        real.calls += 1                                             # every look finds one more call
        return 0.01, real.calls
    real.bill = bill

    def real_models(args, tape) -> SimpleNamespace:
        real.caps.append(args.max_usd)
        return real
    monkeypatch.setattr(learning_real, "real_models", real_models)
    return real


def once() -> list[dict]:
    file = learning_proof.once_file("proof2")
    return [json.loads(line) for line in file.read_text("utf-8").splitlines()] if file.exists() else []


def run(*args) -> int:
    return learning_eval.main(["--set", "proof2", *map(str, args)])


def test_a_dry_run_checks_the_file_and_spends_nothing(sealed, tmp_path, capsys):
    assert run("--file", sealed, "--dry-run") == 0
    shown = capsys.readouterr().out
    assert SECRET not in shown
    told = json.loads(shown)
    assert (told["words"], told["shape"]) == (20, "ok")
    assert "true_words" not in told and "false_words" not in told         # the approver may be looking
    assert told["run_already"] is False
    assert 0 < told["usd_at_most"] < 0.25
    assert not learning_proof.once_file("proof2").exists()


def test_another_file_or_a_broken_one_is_refused_without_a_word_of_it(sealed, tmp_path, capsys):
    broken = json.loads(json.dumps(CROWD))
    del broken["words"][0]["ask"]
    sealed.write_text(json.dumps(broken), "utf-8")
    with pytest.raises(SystemExit, match="its hash differs"):
        run("--file", sealed, "--dry-run")
    digest = hashlib.sha256(sealed.read_bytes()).hexdigest()
    (tmp_path / "crowd_proof2.sha256").write_text(digest, "utf-8")
    with pytest.raises(SystemExit, match="word 1: no 'ask'") as told:
        run("--file", sealed, "--dry-run")
    assert SECRET not in str(told.value) + capsys.readouterr().out


def test_the_list_is_never_played_with_stand_ins_or_without_a_result_file(sealed):
    with pytest.raises(SystemExit, match="only for its one real run"):
        run("--file", sealed)
    with pytest.raises(SystemExit, match="needs --out"):
        run("--file", sealed, "--real")
    with pytest.raises(SystemExit, match="needs --file"):
        run("--real")
    assert not learning_proof.once_file("proof2").exists()


def test_a_sealed_list_needs_ten_true_and_ten_false_words(sealed, tmp_path):
    short = CROWD | {"words": CROWD["words"][:-1]}
    sealed.write_text(json.dumps(short), "utf-8")
    (tmp_path / "crowd_proof2.sha256").write_text(hashlib.sha256(sealed.read_bytes()).hexdigest(), "utf-8")
    with pytest.raises(SystemExit, match="10 true and 9 false words, not 10 of each"):
        run("--file", sealed, "--dry-run")
    good = {"words": [{"word": "w", "true": True, "learned": True, "went_live": True}] * 10,
            "answers_changed": [], "rollback": {"ok": True}, "live_without_a_yes": []}
    assert learning_eval.judge(good)["passed"] and not learning_eval.judge(good, sealed=True)["passed"]


def test_the_real_run_happens_once_and_shows_only_numbers(sealed, tmp_path, stand_ins, capsys):
    out = tmp_path / "result.json"
    stand_ins.try_out = lambda: once() == [] or pytest.fail("marked before the models had answered")
    code = run("--file", sealed, "--real", "--out", out)
    shown, result = capsys.readouterr().out, json.loads(out.read_text("utf-8"))
    assert SECRET not in shown and SECRET in json.dumps(result)
    assert (result["checks"]["true_words_learned"], result["outcome"], code) == ("1 of 10", "failed", 2)
    assert len(result["commit"]) == 40 and once()[0]["sha256"] == result["crowd_sha256"]
    assert [line["event"] for line in once()] == ["start", "end"] and not once()[1]["may_be_repeated"]
    with pytest.raises(SystemExit, match="run already"):
        run("--file", sealed, "--real", "--out", tmp_path / "again.json")
    assert stand_ins.caps == [0.25]                                 # the runbook's cap is the default


# --- N1. nothing is used up for a dull reason ---------------------------------------------------------------

def test_a_model_that_may_not_be_asked_uses_nothing_up(sealed, tmp_path, stand_ins):
    def refused() -> None:
        raise ServiceAway("AccessDenied (invented)")
    stand_ins.try_out = refused
    with pytest.raises(SystemExit, match="nothing is used up"):
        run("--file", sealed, "--real", "--out", tmp_path / "result.json")
    written = json.loads((tmp_path / "result.json").read_text("utf-8"))
    assert once() == [] and written["outcome"] == "not started"


@pytest.mark.parametrize(("person", "reader"), [("reader", ["openai.gpt-oss-120b-1:0"]), ("owner", [])])
def test_the_real_models_are_all_asked_before(monkeypatch, tmp_path, person, reader):
    asked = []

    class Answers:
        name = "fake"

        def __init__(self, model: str = "the chat's model") -> None:
            self.model = model

        def complete(self, **call):
            asked.append(self.model)
            return LLMResponse(text="ok", parsed=None, provider="fake", model=self.model, input_tokens=1,
                               output_tokens=1, cost_usd=0.001, structured_mode="none")

    class Embeds(FakeEmbedder):
        def embed(self, texts, kind):
            asked.append("the embedder")
            return super().embed(texts, kind)
    monkeypatch.setattr(router, "get_provider", lambda name, model="the chat's model": Answers(model))
    monkeypatch.setattr(learning_real, "get_embedder", lambda name: Embeds())
    args = SimpleNamespace(max_usd=1.0, person=person, out=tmp_path / "r.json", go_on=False, port=0)
    real = learning_real.real_models(args, Tape(tmp_path / "replies.jsonl"))
    assert asked == []
    real.try_out()
    writers = ["the chat's model", "deepseek.v3.2", *reader]
    assert asked == ["the embedder", *writers]
    assert real.bill() == (0.001 * len(writers), len(writers))
    assert isinstance(real.models.person, Reader if reader else Owner)


def test_a_wrong_result_folder_stops_before_anything(sealed, tmp_path, stand_ins):
    with pytest.raises(SystemExit, match="nothing was started"):
        run("--file", sealed, "--real", "--out", tmp_path / "missing" / "result.json")
    assert once() == [] and stand_ins.caps == []


def test_every_month_is_saved_when_it_is_known(sealed, tmp_path, stand_ins, monkeypatch):
    out, real_step = tmp_path / "result.json", learning_rounds.steps.run_all

    def stopped_in_march(job, run):
        if run == "month-3":
            raise SystemExit("stopped at the spending cap: $0.25")
        return real_step(job, run)
    monkeypatch.setattr(learning_rounds.steps, "run_all", stopped_in_march)
    assert run("--file", sealed, "--real", "--out", out) == 3
    result = json.loads(out.read_text("utf-8"))
    assert (result["outcome"], len(result["months"]), len(result["words"])) == ("no result", 2, 20)
    assert "spending cap" in result["stopped"] and "checks" not in result
    with pytest.raises(SystemExit, match="run already"):            # a cap is no service that was away
        run("--file", sealed, "--real", "--out", tmp_path / "again.json")


def test_a_full_run_never_stays_at_running(sealed, tmp_path, stand_ins, monkeypatch):
    out, real_write, tried = tmp_path / "result.json", learning_real.write_whole, []

    def held_once(path, text):
        if json.loads(text)["outcome"] == "failed" and not tried:
            tried.append(1)
            raise PermissionError("another program has the file open")
        real_write(path, text)
    monkeypatch.setattr(learning_real, "write_whole", held_once)
    assert run("--file", sealed, "--real", "--out", out) == 2 and tried
    result = json.loads(out.read_text("utf-8"))
    assert result["outcome"] == "failed" and result["checks"]["true_words_learned"] == "1 of 10"
    assert once()[-1]["outcome"] == "failed"


def test_two_runs_at_once_are_one_run(sealed, tmp_path, stand_ins):
    code = ("import sys; from pathlib import Path; from eval import learning_proof as p;"
            "p.RESULTS = Path(sys.argv[1])\n"
            "with p.only_one_run('proof2'): print('mine', flush=True); sys.stdin.read()")
    other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True, cwd=learning_proof.ROOT)
    try:
        assert other.stdout.readline().strip() == "mine"
        with pytest.raises(SystemExit, match="another run of 'proof2' is going on"):
            run("--file", sealed, "--real", "--out", tmp_path / "result.json")
        assert once() == []
    finally:
        other.communicate("")
    with learning_proof.only_one_run("proof2"):                     # the lock ended with its process
        pass


def test_a_sealed_run_needs_committed_code(tmp_path, monkeypatch):
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=tmp_path,
                       check=True, capture_output=True)
    monkeypatch.setattr(learning_proof, "ROOT", tmp_path)
    for folder in ("agentic_reporting", "eval/results"):
        (tmp_path / folder).mkdir(parents=True)
    code = tmp_path / "agentic_reporting" / "a.py"
    code.write_text("a = 1\n", "utf-8")
    git("init", "-q")
    git("add", ".")
    git("commit", "-q", "-m", "one")
    first = learning_proof.commit()["commit"]
    (tmp_path / "eval" / "results" / "x.once").write_text("a result is no code", "utf-8")
    learning_proof.refuse_changed_code()
    code.write_text("a = 2\n", "utf-8")
    with pytest.raises(SystemExit, match="commit the code first"):
        learning_proof.refuse_changed_code()
    assert learning_proof._same_code(first)
    git("add", ".")
    git("commit", "-q", "-m", "two")
    assert not learning_proof._same_code(first)                     # so a list may not run again either


# --- N2. "no result" is not "failed" ------------------------------------------------------------------------

def test_a_service_that_is_away_is_no_result_and_may_run_again(sealed, tmp_path, stand_ins, capsys):
    good = stand_ins.models

    class Away(CodeSQL):
        def complete(self, **call):
            raise ProviderUnavailable("throttled")
    stand_ins.models = learning_crowd.Models(Counted(Away(), lambda: 1.0), good.drafter)
    out = tmp_path / "result.json"
    assert run("--file", sealed, "--real", "--out", out) == 3
    result = json.loads(out.read_text("utf-8"))
    assert (result["outcome"], result["may_be_repeated"]) == ("no result", True)
    assert "failed" not in capsys.readouterr().out.lower() and "checks" not in result
    stand_ins.models = good
    with pytest.raises(SystemExit, match="holds a result already"):       # the first record stays
        run("--file", sealed, "--real", "--out", out)
    assert run("--file", sealed, "--real", "--out", tmp_path / "second.json") == 2
    with pytest.raises(SystemExit, match="run already"):
        run("--file", sealed, "--real", "--out", tmp_path / "third.json")


def test_a_run_that_asked_no_model_is_no_result(sealed, tmp_path, stand_ins, monkeypatch):
    monkeypatch.setattr(learning_eval, "played", lambda *args, **more: PLAYED)
    stand_ins.bill = lambda: (0.0, 2)                               # the two tiny calls, and no more
    assert run("--file", sealed, "--real", "--out", tmp_path / "result.json") == 3
    assert once()[-1]["outcome"] == "no result" and once()[-1]["may_be_repeated"] is False


def test_a_run_that_was_killed_may_not_run_again(sealed, tmp_path, stand_ins):
    learning_proof.note_start("proof2", "a hash")
    with pytest.raises(SystemExit, match="only go on, with --continue"):
        run("--file", sealed, "--real", "--out", tmp_path / "result.json")


def test_a_call_is_tried_again_before_the_service_counts_as_away(monkeypatch):
    waited, left = [], [ProviderUnavailable("one"), ProviderUnavailable("two")]
    monkeypatch.setattr(learning_crowd.time, "sleep", waited.append)

    def call() -> str:
        if left:
            raise left.pop()
        return "ok"
    assert learning_crowd.patiently(call) == "ok" and waited == [5.0, 20.0]
    with pytest.raises(ValueError, match="our own mistake"):
        learning_crowd.patiently(lambda: (_ for _ in ()).throw(ValueError("our own mistake")))


# --- N3. the roll back is judged by the word it takes back --------------------------------------------------

def rolled_back(stage, word: dict) -> dict:
    stage.crowd["_old_answers"] = {word["id"]: learning_eval._public_answer(stage, word)}
    return word


@pytest.mark.parametrize("more", [
    [("umsatz", "France", "country")],                              # the same word in another country, first
    [("um-satz", "Germany", "country")],                            # another spelling: it goes too
    [("umsatz", "France", "country"), ("umsatz", None, "everywhere")],
])
def test_the_roll_back_takes_the_word_of_its_own_country(tmp_path, more):
    stage = small_stage(tmp_path)
    word = rolled_back(stage, UMSATZ)
    names = [LearnedName(word=word_key(typed), typed=typed, target="metric:total_sales", country=country,
                         stage=kind, people=8, since="2027-01-01", item="umsatz")
             for typed, country, kind in [*more, ("umsatz", "Germany", "country")]]
    release(stage, *names)
    result = learning_eval.roll_one_back(stage, [word])
    assert (result["ok"], result["other_words_stayed"]) == (True, True), result


def test_an_offline_run_never_reads_like_a_passed_proof(monkeypatch, capsys):
    monkeypatch.setattr(learning_eval, "played", lambda *args: PLAYED)
    learning_eval.main(["--set", "proof"])
    shown = capsys.readouterr().out
    assert "NOT a proof" in shown and "FAILED: 0 of 10" in shown and "passed" not in shown


def test_the_jobs_model_pays_for_every_call_and_the_crowds_model_once():
    from agentic_reporting.sql_writer import QUESTION_MARKER

    class Priced(CodeSQL):
        def complete(self, **call):
            return super().complete(**call).model_copy(update={"cost_usd": 0.01})
    question = f"{QUESTION_MARKER}\nWhat were total sales in 2013?"
    call = {"system": "", "messages": [{"role": "user", "content": question}], "max_tokens": 10}
    crowd, job = Counted(Priced(), lambda: 1.0), Counted(Priced(), lambda: 1.0, remember=False)
    assert [crowd.complete(**call).cost_usd for _ in range(2)] == [0.01, 0.0]
    assert [job.complete(**call).cost_usd for _ in range(2)] == [0.01, 0.01]
    assert (crowd.spent, job.spent) == (0.01, 0.02)


def test_a_false_word_is_found_in_every_spelling():
    """A false word that went live as "zor-bel" is live."""
    name = LearnedName(word="zor bel", typed="zor-bel", target="metric:total_sales", country="Germany",
                       stage="trial", people=4, since="2027-01-01")
    library = SimpleNamespace(numbers=lambda: [1], version=lambda number: SimpleNamespace(names=(name,)))
    word = {"word": "zorbel", "country": "Germany", "typed": {"t1": "zor-bel"}}
    assert learning_eval.released_in(SimpleNamespace(library=library), word) == [(1, name)]
