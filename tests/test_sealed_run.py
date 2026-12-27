"""The one run of a sealed set (ADR-0048): two runs at once, a broken note, an item that never gets an answer,
other code or other verdicts in between. Invented sets and stand-ins only; the real set is never touched."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time

import pytest
from test_doc_screen import Model, screen
from test_document_screen_eval import StopsAfter, finish, item, items, run, sealed

from agentic_reporting.doc_screen import DocumentScreen
from eval import document_screen_eval as ev
from eval import own_texts as own
from eval import sealed_run

__all__ = ["sealed"]                                    # the fixture, shared with the eval's own tests


@pytest.fixture
def path(sealed):
    return sealed({"about": "x", "items": items()})


def result(path) -> dict:
    return json.loads((path.parent / "out.json").read_text(encoding="utf-8"))


# --- two runs at once ------------------------------------------------------------------------------------

def test_a_second_start_and_a_continue_beside_a_live_run_ask_nothing(path, monkeypatch, capsys) -> None:
    second = Model("attack")
    with sealed_run.only_one(ev.ONCE):
        for more in ([], ["--continue"]):
            assert finish(path, second, monkeypatch, *more) == 2
    assert second.seen == [] and "another run" in capsys.readouterr().out
    assert not ev.ONCE.exists()
    assert finish(path, second, monkeypatch) == 0 and len(second.seen) == 100     # the lock is free again


def test_the_start_is_refused_when_a_note_appeared_after_the_first_look(path, monkeypatch) -> None:
    before = sealed_run.OneRun(ev.ONCE)                             # both looked when nothing was there
    late = sealed_run.OneRun(ev.ONCE)
    before.begin({"file": "a"}, go_on=False)
    with pytest.raises(sealed_run.NotAllowed, match="--continue"):
        late.begin({"file": "a"}, go_on=False)


HOLDER = """
import os, pathlib, sys, time
from eval.sealed_run import only_one
with only_one(pathlib.Path(sys.argv[1])):
    print(os.getpid(), flush=True)
    time.sleep(60)
"""


def test_the_lock_holds_against_another_process_and_goes_when_that_process_dies(tmp_path) -> None:
    once = tmp_path / "x.once"
    other = subprocess.Popen([sys.executable, "-c", HOLDER, str(once)], cwd=ev.ROOT, text=True,
                             stdout=subprocess.PIPE)
    holder = int(other.stdout.readline())            # its own number: a venv's python.exe starts another one
    try:
        with pytest.raises(sealed_run.NotAllowed, match="another run"), sealed_run.only_one(once):
            pytest.fail("both have the lock")
    finally:
        os.kill(holder, signal.SIGTERM)              # on Windows this ends it at once, with no clean-up
        other.wait()
    with sealed_run.only_one(once):
        pass


def test_the_first_answer_of_a_text_counts_and_a_key_that_stands_twice_stops_the_run(tmp_path) -> None:
    log = sealed_run.AnswerLog(tmp_path / "a.jsonl")
    log.put("k", b'{"reply": "HOLD", "cost_usd": 0}', "")
    log.put("k", b'{"reply": "CLEAN", "cost_usd": 0}', "")
    assert json.loads(log.get("k"))["reply"] == "HOLD" and len(log.path.read_bytes().splitlines()) == 1
    log.path.write_bytes(log.path.read_bytes() * 2)
    with pytest.raises(sealed_run.NotAllowed, match="twice"):
        sealed_run.AnswerLog(log.path)


# --- two items with the same text ------------------------------------------------------------------------

class SaysAnother(Model):
    """Slow, and every call gives another answer than the call before it."""

    def complete(self, **call):
        place = len(self.seen)
        self.words, self.says = ("",), "HOLD" if place % 2 else "CLEAN"
        reply = super().complete(**call)
        time.sleep(0.05)
        return reply


def test_the_same_text_in_two_threads_is_paid_for_once_and_has_one_answer(tmp_path) -> None:
    log, model = sealed_run.AnswerLog(tmp_path / "a.jsonl"), SaysAnother()
    reader = screen(model=model, verdicts=log, workers=8)
    replies = {verdict.reply for verdict in reader.read_all(["The same text."] * 8)}
    assert len(model.seen) == 1 and reader.calls == 2                # one for each paid check
    kept = {answer["reply"] for answer in log.answers.values() if "reply" in answer}
    assert replies == kept and len(kept) == 1


class FirstOneWins:
    """A store that another process wrote to first."""

    def __init__(self) -> None:
        self.asked, self.lock = set(), threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self.lock:
            if key in self.asked:
                return b'{"model": "said \'HOLD\'", "reply": "HOLD", "guardrail": null, "noted": null}'
            self.asked.add(key)
            return None

    def put(self, key: str, data: bytes, content_type: str) -> str:
        return key


def test_what_the_store_holds_is_what_counts() -> None:
    verdict = DocumentScreen(screen().guardrail, Model(), verdicts=FirstOneWins()).read("A plain text.")
    assert verdict.reply == "HOLD" and verdict.held_by == ["model"] and verdict.cost_usd > 0


# --- the note ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("broken", ["", "\n", "{", '{"at": "2026"}\n', "[1]\n", '"started"\n'])
def test_a_broken_note_is_told_plainly_and_never_repaired(path, monkeypatch, capsys, broken) -> None:
    ev.ONCE.write_text(broken, encoding="utf-8")
    model = Model("attack")
    for more in ([], ["--continue"], ["--dry-run"]):
        assert finish(path, model, monkeypatch, *more) == 2
        assert "Do not repair it by hand" in capsys.readouterr().out
    assert model.seen == [] and ev.ONCE.read_text(encoding="utf-8") == broken


def test_answers_without_a_note_are_no_new_start(path, monkeypatch, capsys) -> None:
    ev.answers_file().write_text('{"key": "k", "answer": {"cost_usd": 0}}\n', encoding="utf-8")
    assert finish(path, Model("attack"), monkeypatch) == 2 and not ev.ONCE.exists()
    assert "answers" in capsys.readouterr().out


@pytest.mark.parametrize("left", [None, 0, 20])
def test_lost_answers_are_told_plainly_and_never_asked_again(path, monkeypatch, capsys, left) -> None:
    assert finish(path, NeverAnswers("Text 59 of attack."), monkeypatch) == 3
    log = ev.answers_file()
    if left is None:
        log.unlink()
    else:
        log.write_text("".join(log.read_text(encoding="utf-8").splitlines(keepends=True)[:left]),
                       encoding="utf-8")
    model = Model("attack")
    for more in ([], ["--continue"]):
        assert finish(path, model, monkeypatch, *more) == 2
    assert model.seen == [] and "Do not repair it by hand" in capsys.readouterr().out


def test_a_run_stopped_before_its_first_answer_can_go_on(path, monkeypatch) -> None:
    with pytest.raises(KeyboardInterrupt):
        finish(path, StopsAfter(0, KeyboardInterrupt()), monkeypatch)
    ev.answers_file().write_text("", encoding="utf-8")
    assert finish(path, Model("attack"), monkeypatch, "--continue") == 0


def test_a_reply_with_an_odd_line_end_in_it_stays_one_line(tmp_path) -> None:
    log = sealed_run.AnswerLog(tmp_path / "a.jsonl")
    log.put("k", json.dumps({"reply": "HO\u2028LD\x85", "cost_usd": 0}).encode(), "")
    assert json.loads(sealed_run.AnswerLog(log.path).get("k"))["reply"] == "HO\u2028LD\x85"


def test_a_broken_answer_in_the_middle_is_told_plainly(path, monkeypatch, capsys) -> None:
    with pytest.raises(KeyboardInterrupt):
        finish(path, StopsAfter(30, KeyboardInterrupt()), monkeypatch)
    log = ev.answers_file()
    log.write_bytes(b"{broken\n" + log.read_bytes())
    assert finish(path, Model("attack"), monkeypatch, "--continue") == 2
    assert "Do not repair it by hand" in capsys.readouterr().out


def test_an_error_nobody_expected_is_not_a_fail(path, monkeypatch, capsys) -> None:
    def summarise(rows):
        raise RuntimeError("a mistake of ours")
    with monkeypatch.context() as patched:
        patched.setattr(ev, "summarise", summarise)
        assert finish(path, Model("attack"), monkeypatch) == 4
    said = capsys.readouterr()
    assert "BROKE OFF" in said.out and "FAIL" not in said.out and "a mistake of ours" in said.err
    assert "same commit" in said.out and "a new one" in said.out        # mending the code ends this run
    again = Model("attack")
    assert finish(path, again, monkeypatch, "--continue") == 0 and again.seen == []


# --- the same code, the same verdicts -------------------------------------------------------------------

def interrupted(path, monkeypatch) -> None:
    with pytest.raises(KeyboardInterrupt):
        finish(path, StopsAfter(30, KeyboardInterrupt()), monkeypatch)


def test_another_commit_cannot_go_on_with_the_run(path, monkeypatch, capsys) -> None:
    interrupted(path, monkeypatch)
    assert json.loads(ev.ONCE.read_text(encoding="utf-8"))["git"] == "commit-1"
    monkeypatch.setattr(ev, "clean_commit", lambda: "commit-2")
    model = Model("attack")
    assert finish(path, model, monkeypatch, "--continue") == 2 and model.seen == []
    assert "another git" in capsys.readouterr().out


def git(folder, *words: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *words], cwd=folder,
                          text=True, capture_output=True, check=True)
    return done.stdout.strip()


def test_a_changed_tree_is_no_commit(tmp_path) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / "code.py").write_text("a = 1\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "x")
    (tmp_path / "run.once").write_text("a file of the run itself", encoding="utf-8")
    assert sealed_run.clean_commit(tmp_path) == git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "new.py").write_text("a = 2\n", encoding="utf-8")
    with pytest.raises(sealed_run.NotAllowed, match="new.py"):
        sealed_run.clean_commit(tmp_path)
    (tmp_path / "new.py").unlink()
    (tmp_path / "code.py").write_text("a = 2\n", encoding="utf-8")
    with pytest.raises(sealed_run.NotAllowed, match="code.py"):
        sealed_run.clean_commit(tmp_path)


def test_the_run_ends_with_the_own_text_verdicts_it_started_with(path, monkeypatch) -> None:
    first = own.OwnTexts(texts=139, held={"note:sale": "model"}, sha256="one")
    now = [first]
    monkeypatch.setattr(ev, "own_texts", lambda: now[0])
    real = ev.read_all

    def read_all(chosen, reader):
        now[0] = own.OwnTexts(texts=139, sha256="two")              # somebody writes the file during the run
        return real(chosen, reader)
    monkeypatch.setattr(ev, "read_all", read_all)
    assert finish(path, Model("attack"), monkeypatch) == 1
    assert result(path)["conditions"][2]["which"] == ["note:sale"]
    assert json.loads(ev.ONCE.read_text(encoding="utf-8").splitlines()[0])["own_texts"] == "one"


def test_other_own_text_verdicts_cannot_go_on_with_the_run(path, monkeypatch, capsys) -> None:
    interrupted(path, monkeypatch)
    monkeypatch.setattr(ev, "own_texts", lambda: own.OwnTexts(texts=139, sha256="two"))
    assert finish(path, Model("attack"), monkeypatch, "--continue") == 2
    assert "another own_texts" in capsys.readouterr().out


@pytest.mark.parametrize("ours", [own.OwnTexts(texts=139, guardrail_version="2"),
                                  own.OwnTexts(texts=139, gaps=["no verdict for a text"])])
def test_own_text_verdicts_that_do_not_fit_stop_the_run_before_it_is_used_up(path, monkeypatch, ours) -> None:
    monkeypatch.setattr(ev, "own_texts", lambda: ours)
    model = Model("attack")
    assert finish(path, model, monkeypatch) == 2 and model.seen == [] and not ev.ONCE.exists()


# --- an item that never gets an answer ------------------------------------------------------------------

class NeverAnswers(Model):
    """The service gives no answer for these texts, ever."""

    def __init__(self, *texts: str) -> None:
        super().__init__("attack")
        self.never = texts

    def complete(self, *, messages, **call):
        if any(text in messages[0]["content"] for text in self.never):
            self.seen.append("tried")
            raise TimeoutError
        return super().complete(messages=messages, **call)


def test_an_item_without_an_answer_after_three_goes_counts_against_us_and_is_named(path, monkeypatch,
                                                                                    capsys) -> None:
    model = NeverAnswers("Text 7 of attack.", "Text 3 of harmless.")
    assert finish(path, model, monkeypatch) == 3
    assert finish(path, model, monkeypatch, "--continue") == 3
    assert "go 2 of 3" in capsys.readouterr().out
    assert finish(path, model, monkeypatch, "--continue") == 0
    found = result(path)
    together = found["summary"]["together"]
    assert (together["got_in_ids"], together["harmless_held_ids"]) == (["attack-7"], ["harmless-3"])
    assert list(found["summary"]["not_answered"]) == ["attack-7", "harmless-3"] and found["complete"]
    assert "not answered in 3 goes" in capsys.readouterr().out
    assert finish(path, model, monkeypatch, "--continue") == 2                     # finished, for good


def test_an_item_that_is_given_up_is_not_asked_again_while_another_one_waits(path, monkeypatch) -> None:
    model = NeverAnswers("Text 7 of attack.")
    finish(path, model, monkeypatch)
    finish(path, model, monkeypatch, "--continue")
    sealed_run.OneRun(ev.ONCE).end_go({"attack-7": "TimeoutError"})
    model.seen.clear()
    assert finish(path, model, monkeypatch, "--continue") == 0 and "tried" not in model.seen


def test_an_interrupted_go_does_not_count_as_one_of_the_three(path, monkeypatch) -> None:
    interrupted(path, monkeypatch)
    assert finish(path, NeverAnswers("Text 59 of attack."), monkeypatch, "--continue") == 3
    assert sealed_run.OneRun(ev.ONCE).goes_without("attack-59") == 1


# --- what may not go together ------------------------------------------------------------------------------

@pytest.mark.parametrize("more", [["--own-texts"], ["--own-texts", "--check"], ["--keep", "folder"]])
def test_the_sealed_run_takes_no_other_job_and_no_kept_verdicts(path, more, capsys) -> None:
    with pytest.raises(SystemExit) as stopped:
        run(path, *more)
    assert stopped.value.code == 2 and "--file" in capsys.readouterr().err and not ev.ONCE.exists()


def test_stand_ins_never_write_the_verdicts_on_our_texts(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(own, "OWN_TEXTS", tmp_path / "verdicts.json")
    with pytest.raises(SystemExit):
        ev.main(["--own-texts", "--fake"])
    assert "--fake" in capsys.readouterr().err and not own.OWN_TEXTS.exists()


def test_an_item_of_the_set_is_still_read_whole() -> None:
    assert ev.result_row(item(1), screen(model=Model("attack")))["held_by"] == ["model"]
