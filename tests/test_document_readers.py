"""Who may find a restricted document in the live chat (ADR-0038): the groups in the verified token,
all the way from the request to the search. Design audit, 23 Dec 2026. Offline."""

from __future__ import annotations

import pytest

pytest.importorskip("moto")

from test_web_api import ASHA, BEA, RAVI, aws, call, chat_app, web  # noqa: F401

from agentic_reporting.agents.sales_chat.rag import FakeRagProvider
from agentic_reporting.core.identity import user_from_claims
from agentic_reporting.data.doc_index import memory_index
from agentic_reporting.data.documents import Chunk, Documents
from agentic_reporting.data.embeddings import FakeEmbedder

QUESTION = "How long is the zorbulax warranty?"
SECRET = Chunk("doc:terms:p1", "doc", "Supplier terms, page 1", "The zorbulax warranty lasts 31 months.",
               meta={"readers": ["finance"]})
OPEN = Chunk("doc:flyer:p1", "doc", "Flyer, page 1", "Helmets come in three colours.",
             meta={"readers": ["all"]})
FINANCE = {**RAVI, "cognito:groups": "[finance]"}


@pytest.fixture(params=["index", "whole set in the prompt"])
def app(request, chat_app):  # noqa: F811
    index = None
    if request.param == "index":
        index = memory_index(FakeEmbedder())
        index.sync([SECRET, OPEN])
    chat_app.docs = Documents([SECRET, OPEN], FakeRagProvider(), index)
    return chat_app


def ask(web, app, who):  # noqa: F811
    code, body = call(web, app, "POST", "/api/me/ask", {"message": QUESTION}, who=who)
    assert code == 200
    return body["answer"]


def test_a_member_of_the_group_gets_the_answer(web, app):  # noqa: F811
    answer = ask(web, app, FINANCE)
    assert "31 months" in answer["text"]
    assert [c["id"] for c in answer["citations"]] == ["doc:terms:p1"]


@pytest.mark.parametrize("who", [RAVI, ASHA, BEA], ids=["no group", "approver", "analyst and approver"])
def test_nobody_else_learns_anything(web, app, who):  # noqa: F811
    answer = ask(web, app, who)
    assert "31 months" not in str(answer) and "doc:terms" not in str(answer)


def test_the_public_chat_and_a_group_in_the_body_get_nothing(web, app):  # noqa: F811
    code, public = app.ask({"question": QUESTION, "readers": ["finance"], "groups": ["finance"]})
    assert code == 200 and "31 months" not in str(public)
    code, body = call(web, app, "POST", "/api/me/ask", {"message": QUESTION, "groups": ["finance"],
                                                        "cognito:groups": "[finance]"}, who=RAVI)
    assert code == 200 and "31 months" not in str(body)


def test_a_document_group_is_never_a_role():
    user = user_from_claims({**RAVI, "cognito:groups": "[finance]"})
    assert user.groups == {"finance"} and user.roles == frozenset()


def test_an_upload_and_a_removal_show_on_the_next_question(web, chat_app):  # noqa: F811
    index = memory_index(FakeEmbedder())
    chat_app.docs = Documents([], FakeRagProvider(), index)
    assert "31 months" not in str(ask(web, chat_app, FINANCE))
    index.sync([SECRET], part="doc:terms")                      # what the upload pipeline does
    assert "31 months" in ask(web, chat_app, FINANCE)["text"]
    index.sync([], part="doc:terms")
    assert "31 months" not in str(ask(web, chat_app, FINANCE))
