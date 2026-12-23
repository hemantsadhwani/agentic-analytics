"""Who may find a restricted document in the live chat (ADR-0038): the groups in the verified token,
all the way from the request to the search. Design audit, 23 Dec 2026. Offline."""

from __future__ import annotations

import pytest

pytest.importorskip("moto")

from test_web_api import ASHA, BEA, RAVI, aws, call, chat_app, web  # noqa: F401

from agentic_reporting.doc_index import DocIndex
from agentic_reporting.documents import Chunk, Documents
from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.identity import user_from_claims
from agentic_reporting.rag import FakeRagProvider

QUESTION = "How long is the zorbulax warranty?"
SECRET = Chunk("doc:terms:p1", "doc", "Supplier terms, page 1", "The zorbulax warranty lasts 31 months.",
               meta={"readers": ["finance"]})
OPEN = Chunk("doc:flyer:p1", "doc", "Flyer, page 1", "Helmets come in three colours.",
             meta={"readers": ["all"]})
FINANCE = {**RAVI, "cognito:groups": "[finance]"}


@pytest.fixture(params=["index", "whole set in the prompt"])
def app(request, chat_app, tmp_path):  # noqa: F811
    index = None
    if request.param == "index":
        index = DocIndex(tmp_path / "docs.sqlite", FakeEmbedder())
        index.sync([SECRET, OPEN])
    chat_app.docs = Documents([SECRET, OPEN], FakeRagProvider(), index)
    yield chat_app
    if index is not None:
        index.close()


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


def test_the_signed_in_chat_looks_for_new_uploads_on_every_question(web, chat_app):  # noqa: F811
    class Remote:
        baked = None
        looks = 0

        def current(self):
            self.looks += 1
            return None

    chat_app.remote_docs = Remote()
    for _ in range(3):
        web.deps(chat_app)
    assert chat_app.remote_docs.looks == 3
