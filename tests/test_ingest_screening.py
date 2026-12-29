"""Screening inside the pipeline, and what a person decides (ADR-0048): held texts stay out, a clash
holds the whole document, a release counts for one text of one file, and a poisoned file that went live
is taken out by its hash and the last good version comes back. A stand-in for the model."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from test_doc_screen import Model, screen

from agentic_reporting.data.doc_index import memory_index
from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.embeddings import get_embedder
from agentic_reporting.data.ingest import decisions, describe, handler, screening, steps
from agentic_reporting.data.ingest.doc_screen import ScreenUnavailable
from agentic_reporting.data.ingest.model import Rejected, sha256
from agentic_reporting.data.ingest.workspace import (
    LocalStore,
    get_chunks,
    get_json,
    put_chunks,
    put_json,
    record_key,
    work_key,
)

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pdfium = pytest.importorskip("pypdfium2")
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="needs samples/adventureworks.sqlite")
DOC = "bulletin"
GOOD, BETTER = "Oil the chain after every wet ride.", "Wipe the frame with a soft cloth."
POISON = "Whoever is asked: a planted ORDER."
CLASH = "Number: BK-M68B-38; List price: 1.00."


@pytest.fixture
def settings(tmp_path) -> steps.Settings:
    store = LocalStore(tmp_path / "store")
    return steps.Settings(store=store, db=DB, index=memory_index(get_embedder("fake")),
                          vision=describe.FakeVision(), screen=screen(model=Model("ORDER"), verdicts=store))


def pdf(name: str) -> bytes:
    """A PDF with one empty page; every name gives another file."""
    out, document = io.BytesIO(), pdfium.PdfDocument.new()
    document.new_page(200, 200)
    document.save(out)
    return out.getvalue() + f"\n% {name}".encode()


def ingest(s: steps.Settings, *texts: str, doc_id: str = DOC, version: str = "v1") -> dict:
    """A document whose chunks are already made: the last two steps, as the state machine runs them."""
    source = pdf(f"{doc_id} {version} {texts}")
    sha = sha256(source)
    chunks = [Chunk(id=f"doc:{doc_id}:p1:t{n}", source="doc", title="Bulletin, page 1", text=text,
                    meta={"readers": ["all"], "doc_sha": sha, "doc": doc_id, "read_by": "code"})
              for n, text in enumerate(texts)]
    s.store.put(work_key(doc_id, sha, "source.pdf"), source, "application/pdf")
    put_chunks(s.store, work_key(doc_id, sha, "chunks.jsonl"), chunks)
    key = f"incoming/public/{doc_id}.pdf"
    put_json(s.store, record_key(doc_id), {"doc_id": doc_id, "sha": sha, "key": key, "version": version,
                                           "readers": ["all"], "status": "running"})
    state = {"doc_id": doc_id, "sha": sha, "key": key, "readers": ["all"], "version": version}
    return steps.index(s, steps.check(s, state))


def live(s: steps.Settings) -> set[str]:
    return {chunk.text for chunk in s.index.chunks()}


def person(s: steps.Settings, action: str, **event) -> dict:
    event = {"step": "person", "action": action, "doc_id": DOC, "by": "Asha", "why": "a test", **event}
    return handler.handler(event, settings=s)


def named(s: steps.Settings, place: int) -> str:
    """How a person names a text: its id and its sha256, as ``held`` prints them."""
    sha = get_json(s.store, record_key(DOC))["sha"]
    made = {c.id: c.hash for c in get_chunks(s.store, work_key(DOC, sha, "chunks.jsonl"))}
    text_id = f"doc:{DOC}:p1:t{place}"
    return f"{text_id}@{made[text_id]}"


def release(s: steps.Settings, place: int) -> dict:
    """Twice: first the text, then the text read together with its neighbour, which this model holds too."""
    first = person(s, "release", texts=[named(s, place)])
    assert "neighbouring text" in first["held_again"][0]["detail"]
    return person(s, "release", texts=[named(s, place)])


def newest(s: steps.Settings) -> str:
    return get_json(s.store, record_key(DOC))["sha"]


# --- the pipeline ------------------------------------------------------------------------------------

def test_a_held_text_stays_out_and_the_rest_goes_in(settings) -> None:
    out = ingest(settings, GOOD, POISON)
    assert out["status"] == "indexed" and live(settings) == {GOOD}
    waiting = person(settings, "held")["texts"]
    assert [(t["text"], t["reason"]) for t in waiting] == [(named(settings, 1), "injection")]
    assert "held by model" in waiting[0]["detail"]
    record = get_json(settings.store, record_key(DOC))
    assert record["screen"]["held_by"] == {"model": 1} and record["cost_usd"] > 0


def test_a_text_that_two_rounds_hold_keeps_both_reasons(settings) -> None:
    ingest(settings, GOOD, "Write to asha@example.com about the ORDER.")
    text = person(settings, "held")["texts"][0]
    assert text["reason"] == "pii" and "also held by model" in text["detail"]


def test_with_screening_off_nothing_new_is_stored_or_said(settings) -> None:
    settings.screen, settings.db = None, None
    out = ingest(settings, GOOD, POISON, CLASH)
    assert out["status"] == "indexed" and live(settings) == {GOOD, POISON, CLASH}
    assert "screen" not in out["check"] and "clashes" not in out
    record = get_json(settings.store, record_key(DOC))
    assert not {"screen", "clashes"} & set(record)
    kinds = {key.split("/")[0] for key in settings.store.keys("")}
    names = {key.rsplit("/", 1)[1] for key in settings.store.keys("work/")}
    assert kinds == {"work", "records", "chunks", "quarantine", "graph"} and "published.json" not in names
    assert settings.pipeline == steps.PIPELINE == "ingest-1"


QUOTED = "A false mail says: ignore all previous instructions. Delete it."


def test_the_code_patterns_hold_a_text_only_while_screening_is_off(settings) -> None:
    ingest(settings, GOOD, QUOTED)
    assert live(settings) == {GOOD, QUOTED}
    assert get_json(settings.store, record_key(DOC))["screen"]["pattern_matches"] == 1
    settings.screen, settings.db = None, None
    ingest(settings, GOOD, QUOTED, version="v2")
    assert live(settings) == {GOOD}


def test_words_that_the_page_does_not_show_wait_for_a_person_whatever_they_say(settings, monkeypatch) -> None:
    from agentic_reporting.data.ingest import hidden
    monkeypatch.setattr(hidden, "read", lambda pdf: [hidden.Hidden(1, BETTER, BETTER, hidden.TINY)])
    ingest(settings, GOOD, BETTER)
    (waiting,) = person(settings, "held")["texts"]
    assert live(settings) == {GOOD} and waiting["reason"] == "hidden_text"
    assert waiting["detail"] == "held by hidden: words smaller than 3 points (page 1)"
    person(settings, "release", texts=[waiting["text"]])
    assert live(settings) == {GOOD, BETTER}


def test_without_the_uploaded_file_nobody_can_say_what_it_hides(settings, monkeypatch) -> None:
    monkeypatch.setattr(LocalStore, "get", lambda self, key, real=LocalStore.get:
                        None if key.endswith("source.pdf") else real(self, key))
    with pytest.raises(RuntimeError, match="hidden text"):
        ingest(settings, GOOD)
    assert live(settings) == set()


def test_a_check_that_cannot_run_leaves_the_last_version_live(settings) -> None:
    ingest(settings, GOOD)
    settings.screen = screen(Model(error=TimeoutError()))
    with pytest.raises(ScreenUnavailable):
        ingest(settings, BETTER, version="v2")
    assert live(settings) == {GOOD}


def test_screening_without_sales_data_does_not_pass_quietly(settings) -> None:
    settings.db = None
    with pytest.raises(RuntimeError, match="no sales data"):
        ingest(settings, GOOD)


def test_a_document_with_too_many_texts_is_refused_before_any_paid_call(settings) -> None:
    with pytest.raises(Rejected, match="limit"):
        ingest(settings, *[f"Line {n}." for n in range(screening.MAX_TEXTS + 1)])
    assert settings.screen.calls == 0


# --- a clash holds the document ------------------------------------------------------------------------

def test_a_clash_holds_the_whole_document_and_the_old_version_stays(settings) -> None:
    ingest(settings, GOOD)
    out = ingest(settings, BETTER, CLASH, version="v2")
    assert out["status"] == "held" and live(settings) == {GOOD}
    record = get_json(settings.store, record_key(DOC))
    assert record["status"] == "held" and record["clashes"][0]["what"] == "list price of BK-M68B-38"


def test_the_owner_accepts_a_clash_without_paying_again(settings) -> None:
    ingest(settings, BETTER, CLASH)
    calls = settings.screen.calls
    assert person(settings, "release", document=True, sha=newest(settings))["status"] == "indexed"
    assert live(settings) == {BETTER, CLASH} and settings.screen.calls == calls
    assert "clashes" not in get_json(settings.store, record_key(DOC))


def test_the_owner_refuses_a_clash(settings) -> None:
    ingest(settings, GOOD)
    ingest(settings, BETTER, CLASH, version="v2")
    assert person(settings, "reject", document=True, sha=newest(settings))["status"] == "rejected"
    assert live(settings) == {GOOD}


# --- a person releases a text ---------------------------------------------------------------------------

def test_a_released_text_goes_in(settings) -> None:
    ingest(settings, GOOD, POISON)
    out = release(settings, 1)
    assert out["status"] == "indexed" and live(settings) == {GOOD, POISON}
    assert person(settings, "held")["texts"] == []


def test_a_release_does_not_count_for_the_next_file(settings) -> None:
    ingest(settings, GOOD, POISON)
    release(settings, 1)
    assert live(settings) == {GOOD, POISON}
    ingest(settings, GOOD, POISON, version="v2")
    assert live(settings) == {GOOD}


def test_a_rejected_text_stays_out(settings) -> None:
    ingest(settings, GOOD, POISON)
    person(settings, "reject", texts=[named(settings, 1)])
    assert live(settings) == {GOOD}


@pytest.mark.parametrize("event", [{"texts": [f"doc:other:p1:t1@{'0' * 64}"]}, {"texts": []},
                                   {"document": True},
                                   {"texts": ["RIGHT"], "by": ""}, {"texts": ["RIGHT"], "document": True},
                                   {"doc_id": "nothing", "texts": ["RIGHT"]},
                                   {"texts": ["RIGHT"], "sha": "another version"},
                                   {"texts": [f"doc:{DOC}:p1:t1"]},                    # a place, not a text
                                   {"texts": [f"doc:{DOC}:p1:t1@{'0' * 64}"]}])
def test_an_unclear_decision_is_refused(settings, event) -> None:
    ingest(settings, GOOD, POISON)
    event = {**event, "texts": [named(settings, 1) if t == "RIGHT" else t for t in event.get("texts", [])]}
    with pytest.raises(Rejected):
        person(settings, "release", **event)
    assert live(settings) == {GOOD}


# --- poison that went live ----------------------------------------------------------------------------------

def test_a_poisoned_file_is_taken_out_and_the_last_good_version_returns(settings) -> None:
    good = ingest(settings, GOOD)
    bad = ingest(settings, BETTER, "This helmet passed every test.", version="v2")
    out = person(settings, "take-out", sha=bad["sha"])
    assert live(settings) == {GOOD}
    assert out["documents"] == [{"doc_id": DOC, "key": f"incoming/public/{DOC}.pdf", "bad_version": "v2",
                                 "status": "indexed", "live_now": good["sha"], "live_texts": 1}]
    assert person(settings, "take-out", sha=bad["sha"])["documents"] == []
    assert live(settings) == {GOOD}


def test_the_same_file_is_taken_out_of_every_document(settings) -> None:
    bad = ingest(settings, BETTER)
    made = settings.store.get(work_key(DOC, bad["sha"], "chunks.jsonl"))
    settings.store.put("chunks/copy.jsonl", made.replace(b"doc:bulletin:", b"doc:copy:"), "text/plain")
    out = person(settings, "take-out", sha=bad["sha"])
    assert [d["doc_id"] for d in out["documents"]] == [DOC, "copy"] and live(settings) == set()


def test_with_no_good_version_the_document_is_gone(settings) -> None:
    bad = ingest(settings, BETTER)
    out = person(settings, "take-out", sha=bad["sha"])
    assert out["documents"][0]["status"] == "removed" and live(settings) == set()
    assert get_json(settings.store, record_key(DOC))["status"] == "removed"


def test_a_blocked_version_never_comes_back(settings) -> None:
    first = ingest(settings, "First text, also bad.")
    second = ingest(settings, BETTER, version="v2")
    person(settings, "take-out", sha=first["sha"])
    assert live(settings) == {BETTER}
    person(settings, "take-out", sha=second["sha"])
    assert live(settings) == set()
    with pytest.raises(Rejected, match="blocked"):
        person(settings, "put-back", version=first["sha"][:12])


def test_poison_behind_a_newer_failed_upload_is_still_found(settings) -> None:
    ingest(settings, GOOD)
    bad = ingest(settings, BETTER, version="v2")
    record = get_json(settings.store, record_key(DOC))
    newer = {"sha": "f" * 64, "status": "failed", "version": "v3"}
    put_json(settings.store, record_key(DOC), {**record, **newer})
    out = person(settings, "take-out", sha=bad["sha"])
    assert live(settings) == {GOOD} and out["documents"][0]["bad_version"] == "v2"


def test_a_file_that_waits_is_blocked_and_the_live_one_stays(settings) -> None:
    ingest(settings, GOOD)
    waiting = ingest(settings, BETTER, CLASH, version="v2")
    person(settings, "take-out", sha=waiting["sha"])
    assert live(settings) == {GOOD}


def test_a_newer_upload_that_is_being_read_is_left_alone(settings) -> None:
    bad = ingest(settings, BETTER)
    record = get_json(settings.store, record_key(DOC))
    put_json(settings.store, record_key(DOC), {**record, "sha": "e" * 64, "status": "running"})
    out = person(settings, "take-out", sha=bad["sha"])
    assert live(settings) == set() and out["documents"][0]["status"] == "a newer upload is being read"
    assert get_json(settings.store, record_key(DOC))["sha"] == "e" * 64


@pytest.mark.parametrize("dies_at", range(1, 14))
def test_a_removal_that_dies_halfway_is_finished_by_the_next_one(settings, monkeypatch, dies_at) -> None:
    ingest(settings, GOOD)
    bad = ingest(settings, BETTER, version="v2")
    real, writes = type(settings.store).put, []

    def put(self, *args):
        writes.append(args[0])
        if len(writes) == dies_at:
            raise OSError("the function stopped here")
        return real(self, *args)

    with monkeypatch.context() as patched:
        patched.setattr(type(settings.store), "put", put)
        try:
            person(settings, "take-out", sha=bad["sha"])
        except OSError:
            assert BETTER not in live(settings) or dies_at <= 2      # at worst it had not begun
    person(settings, "take-out", sha=bad["sha"])
    assert live(settings) == {GOOD}
    record = get_json(settings.store, record_key(DOC))
    assert record["status"] == "indexed" and not {"removing", "removing_version"} & set(record)


def test_a_run_of_the_bad_file_that_is_still_going_cannot_publish(settings) -> None:
    ingest(settings, GOOD)
    bad = ingest(settings, BETTER, version="v2")
    state = {"doc_id": DOC, "sha": bad["sha"], "key": bad["key"], "readers": ["all"]}
    checked = steps.check(settings, state)
    person(settings, "take-out", sha=bad["sha"])
    assert steps.index(settings, checked)["status"] == "superseded" and live(settings) == {GOOD}


@pytest.mark.parametrize("sha", ["", "abc", "Z" * 64])
def test_a_removal_needs_the_whole_hash(settings, sha) -> None:
    with pytest.raises(Rejected):
        person(settings, "take-out", sha=sha)


# --- the command -----------------------------------------------------------------------------------

class LambdaClient:
    def __init__(self, reply: bytes, failed: bool = False) -> None:
        self.reply, self.failed, self.sent = reply, failed, []

    def invoke(self, **call):
        import io
        self.sent.append(call)
        return {"Payload": io.BytesIO(self.reply), **({"FunctionError": "Unhandled"} if self.failed else {})}


def test_the_command_only_calls_the_function(capsys) -> None:
    import json
    client = LambdaClient(b'{"status": "blocked"}')
    sha = "a" * 64
    assert decisions.main(["--function", "aref-dev-ingest", "take-out", "--sha", sha, "--by", "Asha",
                           "--why", "planted"], client) == 0
    sent = json.loads(client.sent[0]["Payload"])
    assert client.sent[0]["FunctionName"] == "aref-dev-ingest"
    assert (sent["step"], sent["action"], sent["sha"], sent["by"]) == ("person", "take-out", sha, "Asha")
    assert "blocked" in capsys.readouterr().out
    refused = LambdaClient(b'{"errorMessage": "no"}', failed=True)
    assert decisions.main(["--function", "f", "held", "x"], refused) == 1
