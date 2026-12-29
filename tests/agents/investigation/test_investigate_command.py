"""``python -m agentic_reporting.agents.investigation``: one offline run by hand, from the question to the answer."""

from __future__ import annotations

import pytest
from investigate_helpers import AW

from agentic_reporting.agents.investigation.__main__ import main


def test_the_command_answers_offline_and_shows_what_ran(capsys: pytest.CaptureFixture[str]) -> None:
    ended = main(["Why did total sales fall in December 2013?", "--db", str(AW), "--state", "off"])
    shown = capsys.readouterr().out
    assert ended == 0, shown
    assert "[answered] route=investigate" in shown and "Total sales fell from 5,197,155" in shown
