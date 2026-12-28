"""The owner's way back: one number, one line in the history (ADR-0046)."""

from __future__ import annotations

import pytest
from learning_helpers import approve

from agentic_reporting.learning.__main__ import main
from agentic_reporting.learning.learner import library_from_env
from agentic_reporting.learning.names import LearnedName, NamesVersion


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("LEARNING_STORE", (tmp_path / "learning").as_uri())
    library = library_from_env()
    word = LearnedName(word="sell out", typed="sell-out", target="metric:reseller_sales", country="France",
                       stage="country", people=8, since="2027-01-01")
    approve(library, word)
    library.release(NamesVersion(version=0, run="january", day="2027-01-01", based_on=0, why="1 name",
                                 names=(word,)))
    return library


def test_rolling_back_is_one_number_and_leaves_a_reason(library, capsys):
    assert main(["rollback", "--to", "0", "--why", "wrong in France"]) == 0
    assert library.live().names == ()
    shown = capsys.readouterr().out
    assert "live: version 0 of 1" in shown and "1 -> 0 by owner: wrong in France" in shown
    assert main(["rollback", "--to", "1", "--why", "right after all"]) == 0
    assert [name.typed for name in library.live().names] == ["sell-out"]


def test_one_word_is_taken_back_as_typed(library, capsys):
    assert main(["take-back", "Sell-Out", "--country", "France", "--why", "wrong"]) == 0
    assert library.live().names == () and library.held()[0].word == "sell out"
    assert main(["take-back", "sell-out", "--country", "France", "--why", "again"]) == 1
    assert main(["rollback", "--to", "9", "--why", "no such version"]) == 1
    assert "nothing changed" in capsys.readouterr().err


def test_a_no_is_kept_for_every_spelling_until_it_is_allowed_again(library, capsys):
    assert main(["refuse", "sellout", "--why", "another measure"]) == 0
    assert library.live().names == ()
    assert library.blocks().stops("sell out", "France") and library.blocks().stops("sellout", "Germany")
    assert main(["show"]) == 0
    assert "refused: sellout (every country): another measure" in capsys.readouterr().out
    assert main(["allow", "Sell Out"]) == 0
    assert not library.blocks().stops("sell out", "France")
    assert main(["allow", "sell-out"]) == 1                          # there is nothing left to allow
