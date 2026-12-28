"""The owner's page: what it shows, what it keeps, and who may talk to it (ADR-0046, the third proof)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest
from learning_helpers import GERMANS, UMSATZ, small_stage
from session_helpers import needs_aw

from agentic_reporting.learning.approvals import Waiting
from eval import learning_owner
from eval.learning_owner import NO_REASON, Owner, in_page_order
from eval.learning_people import Answer
from eval.learning_rounds import play_month

WORDS = [Waiting(id=f"{word}.germany.{number}", word=word, typed=word, country="Germany",
                 target="metric:total_sales", since="2027-01-31",
                 paper={"word": word, "who_gets_it": "people who ask about Germany"})
         for number, word in enumerate(["umsatz", "fixies", "<b>kasse</b>"])]


@pytest.fixture
def owner(tmp_path):
    with Owner(tmp_path / "owner.json", port=0, goodbye_seconds=0) as owner:
        yield owner


def ask(owner: Owner, path: str = "/state", body: dict | None = None, **headers: str) -> tuple[int, dict]:
    """What the page does: GET without a body, POST with one."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(owner.address.rstrip("/") + path, data,
                                     {"X-Token": owner.token} | headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return reply.status, json.load(reply)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def until_asking(owner: Owner) -> dict:
    while True:
        state = ask(owner)[1]
        if state["phase"] == "asking":
            return state


def click(owner: Owner, word: Waiting, yes: bool | None, why: str = "") -> int:
    return ask(owner, "/answer", {"id": word.id, "yes": yes, "why": why})[0]


def test_the_answers_come_back_when_they_are_sent_and_not_before(owner):
    with ThreadPoolExecutor(1) as program:
        waiting = program.submit(owner.answer_all, 1, WORDS)
        until_asking(owner)
        assert click(owner, WORDS[0], True, " the same thing ") == 200
        assert click(owner, WORDS[1], None, "only a reason so far") == 200
        assert click(owner, WORDS[2], False) == 200
        assert ask(owner, "/send", {})[0] == 409 and not waiting.done()          # one has no yes and no no
        assert click(owner, WORDS[1], True) == 200 and click(owner, WORDS[1], False) == 200     # changed
        assert ask(owner, "/send", {})[0] == 200
        assert waiting.result(10) == {WORDS[0].id: Answer(True, "the same thing"),
                                      WORDS[1].id: Answer(False, NO_REASON),
                                      WORDS[2].id: Answer(False, NO_REASON)}
    assert click(owner, WORDS[0], False) == 409                                   # sent is sent
    assert ask(owner)[1]["phase"] == "playing"
    (took,) = owner.times()
    assert (took["month"], took["words"]) == (1, 3) and took["seconds"] >= 0


def test_every_click_survives_a_reload_and_a_crash(tmp_path):
    file = tmp_path / "owner.json"
    first = Owner(file)
    first.phase, first.month, first.cards = "asking", 1, WORDS
    first.state()
    first.keep({"id": WORDS[0].id, "yes": True, "why": "turnover"})
    shown = {card["id"]: card["answer"] for card in first.state()["cards"]}             # a reload
    assert shown == {WORDS[0].id: {"yes": True, "why": "turnover"}, WORDS[1].id: None, WORDS[2].id: None}
    second = Owner(file, go_on=True)                                                    # another process
    second.phase, second.month, second.cards = "asking", 1, WORDS
    assert {card["id"]: card["answer"] for card in second.state()["cards"]} == shown
    for word in WORDS[1:]:
        second.keep({"id": word.id, "yes": False})
    second.send()
    third = Owner(file, go_on=True)
    assert third.answer_all(1, WORDS)[WORDS[0].id] == Answer(True, "turnover")          # not asked again
    assert third.phase == "playing" and third.times() == second.times()
    assert Owner(file).rounds == []                                         # a new run starts with nothing


def test_the_cards_stand_in_an_order_that_says_nothing():
    order = in_page_order(WORDS)
    assert order == in_page_order(WORDS[::-1]) and sorted(order, key=WORDS.index) == WORDS


def test_the_page_gets_the_papers_and_nothing_else(owner):
    owner.phase, owner.month, owner.cards = "asking", 1, WORDS
    state = ask(owner)[1]
    assert set(state) == {"phase", "month", "cards", "token"}
    assert state["cards"][0] == {"id": WORDS[0].id, "paper": WORDS[0].paper, "answer": None}


@pytest.mark.parametrize(("path", "body", "headers"), [
    ("/state", None, {"Host": "example.org"}), ("/", None, {"Host": "example.org"}),
    ("/send", {}, {"X-Token": "wrong"}), ("/answer", {}, {"X-Token": "wrong"}),
    ("/send", {}, {"Host": "example.org"})])
def test_another_web_page_cannot_read_or_answer(owner, path, body, headers):
    assert ask(owner, path, body, **headers)[0] == 403


@pytest.mark.parametrize("body", [[], {"id": "other", "yes": True}, {"id": WORDS[0].id, "yes": "yes"},
                                  {"id": WORDS[0].id, "yes": True, "why": 5}])
def test_what_is_no_answer_is_refused(owner, body):
    owner.phase, owner.month, owner.cards = "asking", 1, WORDS
    assert ask(owner, "/answer", body)[0] == 409
    assert not any(one["answers"] for one in owner.rounds)


def test_it_is_served_on_this_computer_only_and_a_used_port_is_said(owner, tmp_path):
    assert owner.server.server_address[0] == "127.0.0.1"
    with pytest.raises(SystemExit, match="port .* is in use, choose another"), \
            Owner(tmp_path / "second.json", port=owner.port):
        pass


@pytest.mark.parametrize(("ended", "said"), [("finished", "finished"), (None, "stopped")])
def test_the_open_page_learns_that_the_test_has_ended_and_no_result(tmp_path, ended, said):
    owner = Owner(tmp_path / "owner.json", port=0, goodbye_seconds=20)
    owner.__enter__()
    if ended:
        owner.end(ended)
    with ThreadPoolExecutor(1) as program:
        leaving = program.submit(owner.__exit__)
        while (state := ask(owner)[1])["phase"] == "playing":
            pass
        leaving.result(10)                                      # at once: the page has seen it
    assert (state["phase"], state["cards"]) == (said, [])


def test_the_page_is_one_file_that_loads_nothing_and_never_builds_html_from_a_word():
    page = learning_owner.PAGE.read_text("utf-8")
    assert not re.findall(r"https?://|innerHTML|insertAdjacentHTML|document\.write|@import", page)
    assert "Is this the right number to show to somebody there who types this word?" in page
    assert "The next month is being played. Keep this page open." in page


@needs_aw
def test_a_month_asks_the_owner_everything_at_once_and_a_no_wins(tmp_path):
    """Two spellings with the same letters wait. A yes to one and a no to the other is a no to both."""
    typed = dict(zip(GERMANS[4:], ["um-satz"] * 4, strict=True))
    stage = small_stage(tmp_path, UMSATZ | {"typed": typed})
    asked = []

    class OnePage:
        name = "the owner"

        def answer_all(self, month, words):
            asked.append((month, sorted(word.typed for word in words)))
            return {word.id: Answer(word.typed == "umsatz", NO_REASON) for word in words}
    stage.person = OnePage()
    play_month(stage, 1)
    assert asked == [(1, ["um-satz", "umsatz"])]
    assert [(row["typed"], row["yes"]) for row in stage.answers] == [("um-satz", False)]
    assert not stage.library.yeses().found and not stage.library.waiting()
    play_month(stage, 2)
    assert len(asked) == 1                                              # no word waits: no page
