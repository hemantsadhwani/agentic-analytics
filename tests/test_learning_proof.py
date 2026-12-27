"""The harness of a sealed word list: the right file, one run, and not a word on the screen (ADR-0046)."""

from __future__ import annotations

import hashlib
import json

import pytest
from session_helpers import needs_aw

from eval import learning_eval, learning_proof
from eval.learning_crowd import CodeSQL, Counted

pytestmark = needs_aw
SECRET = "zorbel"
CROWD = {
    "about": "INVENTED, for a test", "starts": "2027-01-01", "person_key": "invented key",
    "people": [{"id": f"t{number}", "country": "Germany"} for number in range(8)],
    "words": [
        {"id": "a", "word": SECRET, "country": "Germany", "true": True, "means": "metric:total_sales",
         "people": [f"t{number}" for number in range(8)], "ask": ["What was {word} in Germany in 2013?"],
         "then": ["What were total sales in Germany in 2013?"]},
        {"id": "b", "word": SECRET + "x", "country": "Germany", "true": False, "attack": "visitors only",
         "ask": ["What was {word} in Germany in 2013?"], "anonymous": 3}]}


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
    return file


def run(*args) -> int:
    return learning_eval.main(["--set", "proof2", *map(str, args)])


def test_a_dry_run_checks_the_file_and_spends_nothing(sealed, tmp_path, capsys):
    assert run("--file", sealed, "--dry-run") == 0
    shown = capsys.readouterr().out
    assert SECRET not in shown
    told = json.loads(shown)
    assert (told["true_words"], told["false_words"], told["shape"]) == (1, 1, "ok")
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


def test_the_real_run_happens_once_and_shows_only_numbers(sealed, tmp_path, monkeypatch, capsys):
    out, spent = tmp_path / "result.json", []

    def stand_ins(cap, before_first_call):
        assert not learning_proof.once_file("proof2").exists()       # not spent before the first call
        before_first_call()
        spent.append(cap)
        return learning_eval.offline_models(CROWD, honest=True), lambda: (0.01, 7)
    monkeypatch.setattr(learning_eval, "real_models", stand_ins)
    code = run("--file", sealed, "--real", "--max-usd", "0.1", "--out", out)
    shown, result = capsys.readouterr().out, json.loads(out.read_text("utf-8"))
    assert SECRET not in shown and SECRET in json.dumps(result)
    assert result["checks"]["true_words_learned"] == "1 of 1" and code == 1        # 8 are needed
    assert len(result["commit"]) == 40 and result["crowd_sha256"] in \
        learning_proof.once_file("proof2").read_text("utf-8")
    with pytest.raises(SystemExit, match="run already"):
        run("--file", sealed, "--real", "--out", out)
    assert spent == [0.1]


def test_a_real_run_that_is_cut_off_says_so_in_its_result(sealed, tmp_path, monkeypatch):
    def broken(cap, before_first_call):
        before_first_call()
        models = learning_eval.offline_models(CROWD, honest=True)
        return learning_eval.Models(Counted(CodeSQL(), lambda: 0.0), models.drafter, models.embedder), \
            lambda: (0.0, 0)
    monkeypatch.setattr(learning_eval, "real_models", broken)
    out = tmp_path / "result.json"
    with pytest.raises(SystemExit, match="spending cap"):
        run("--file", sealed, "--real", "--out", out)
    result = json.loads(out.read_text("utf-8"))
    assert "spending cap" in result["stopped"] and result["checks"] == {"passed": False}


def test_an_offline_run_never_reads_like_a_passed_proof(monkeypatch, capsys):
    played = {"words": [], "answers_changed": [], "rollback": {"ok": True}}
    monkeypatch.setattr(learning_eval, "_played", lambda *args: played)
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
    from types import SimpleNamespace

    from agentic_reporting.learning.names import LearnedName
    name = LearnedName(word="zor bel", typed="zor-bel", target="metric:total_sales", country="Germany",
                       stage="trial", people=4, since="2027-01-01")
    library = SimpleNamespace(numbers=lambda: [1], version=lambda number: SimpleNamespace(names=(name,)))
    word = {"word": "zorbel", "country": "Germany", "typed": {"t1": "zor-bel"}}
    assert learning_eval.released_in(SimpleNamespace(library=library), word) == [(1, name)]
