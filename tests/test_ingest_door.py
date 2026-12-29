"""The door (ADR-0048): only an approved sender's clean PDF comes in, whatever order the facts arrive in."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("pypdfium2")

from agentic_reporting.data.doc_index import memory_index  # noqa: E402
from agentic_reporting.data.embeddings import get_embedder  # noqa: E402
from agentic_reporting.data.ingest import describe, door, handler, steps  # noqa: E402
from agentic_reporting.data.ingest.model import Rejected, sha256  # noqa: E402
from agentic_reporting.data.ingest.workspace import LocalStore, get_json, record_key  # noqa: E402

PDF = (Path(__file__).resolve().parent.parent / "samples" / "documents" / "price_list.pdf").read_bytes()
KEY = "incoming/public/price list.pdf"
ASHA = "AIDAEXAMPLEASHA000001"
APPROVED = {ASHA: "Asha, finance", "AROAEXAMPLEUPLOAD0001": "the upload job"}


class Bucket:
    """The uploads bucket: the current version of each key."""

    def __init__(self) -> None:
        self.now: dict[str, tuple[bytes, str]] = {}

    def fetch(self, bucket: str, key: str):
        return self.now.get(key)


@pytest.fixture
def world(tmp_path):
    bucket = Bucket()
    bucket.now[KEY] = (PDF, "v1")
    settings = steps.Settings(store=LocalStore(tmp_path / "store"), db=None,
                              index=memory_index(get_embedder("fake")), vision=describe.FakeVision(),
                              door=door.Door(APPROVED, bucket.fetch))
    return settings, bucket


def upload(version: str = "v1", size: int = len(PDF)) -> dict:
    return {"event": "created", "bucket": "up", "key": KEY, "size": size, "version": version}


def s3_event(principal: str, version: str = "v1") -> dict:
    return {"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Put",
                         "eventTime": "2026-12-28T00:00:00Z", "userIdentity": {"principalId": principal},
                         "s3": {"bucket": {"name": "up"},
                                "object": {"key": "incoming/public/price+list.pdf", "versionId": version}}}]}


def send(settings, principal: str = f"AWS:{ASHA}", version: str = "v1") -> None:
    handler.handler(s3_event(principal, version), settings=settings)


def scan(settings, verdict: str = "NO_THREATS_FOUND", version: str = "v1") -> None:
    handler.handler({"step": "note_scan", "bucket": "up", "key": KEY, "version": version, "verdict": verdict},
                    settings=settings)


def at_door(settings, event: dict) -> dict:
    return handler.handler({"step": "door", "state": event}, settings=settings)


def test_a_clean_file_from_an_approved_sender_comes_in(world) -> None:
    settings, _ = world
    send(settings)
    scan(settings)
    event = at_door(settings, upload())
    state = steps.land(settings, event)
    record = get_json(settings.store, record_key("price-list"))
    assert event["pending"] is False and state["status"] == "new"
    assert (record["sender"], record["version"], record["sha"]) == ("Asha, finance", "v1", sha256(PDF))


@pytest.mark.parametrize("arrived", [[], [send], [scan]])
def test_it_waits_while_a_fact_is_missing(world, arrived) -> None:
    settings, _ = world
    for fact in arrived:
        fact(settings)
    assert at_door(settings, upload())["pending"] is True
    with pytest.raises(door.NotYet):
        steps.land(settings, upload())


@pytest.mark.parametrize("order", [(send, scan), (scan, send), (send, send, scan, scan)])
def test_the_order_and_a_repeat_of_the_facts_change_nothing(world, order) -> None:
    settings, _ = world
    for fact in order:
        fact(settings)
    assert steps.land(settings, upload())["status"] == "new"


def test_no_verdict_in_time_is_not_clean(world) -> None:
    settings, _ = world
    send(settings)
    event = upload()
    for _ in range(door.POLLS):
        event = at_door(settings, event)
    with pytest.raises(door.DoorTimeout, match="not clean"):
        at_door(settings, event)
    assert get_json(settings.store, record_key("price-list")) is None


@pytest.mark.parametrize("principal", ["AWS:AIDASOMEBODYELSE00001", ASHA.lower(), f"{ASHA}X", "", "AWS:",
                                       "AWS:AROASOMEOTHERROLE0001:AIDAEXAMPLEASHA000001"])
def test_a_sender_not_on_the_list_is_refused_at_once(world, principal) -> None:
    settings, _ = world
    send(settings, principal)
    with pytest.raises(door.DoorRefused, match="approved list"):
        at_door(settings, upload())


def test_a_role_is_known_by_the_role_not_by_its_session_name(world) -> None:
    settings, _ = world
    send(settings, "AWS:AROAEXAMPLEUPLOAD0001:any-name")
    scan(settings)
    steps.land(settings, upload())
    assert get_json(settings.store, record_key("price-list"))["sender"] == "the upload job"


def test_an_empty_list_approves_nobody(world) -> None:
    settings, bucket = world
    settings.door = door.Door({}, bucket.fetch)
    send(settings)
    with pytest.raises(Rejected):
        at_door(settings, upload())


@pytest.mark.parametrize(("verdict", "error"), [
    ("THREATS_FOUND", door.DoorRefused), ("UNSUPPORTED", Rejected), ("ACCESS_DENIED", door.ScanFailed),
    ("FAILED", door.ScanFailed), ("SOMETHING_NEW", door.ScanFailed)])
def test_only_a_clean_verdict_opens_the_door(world, verdict, error) -> None:
    settings, _ = world
    send(settings)
    scan(settings, verdict)
    with pytest.raises(error):
        at_door(settings, upload())


def test_a_later_clean_verdict_does_not_wash_away_a_threat(world) -> None:
    settings, _ = world
    send(settings)
    scan(settings, "THREATS_FOUND")
    scan(settings)
    with pytest.raises(Rejected, match="THREATS_FOUND"):
        at_door(settings, upload())


def test_facts_about_one_version_say_nothing_about_another(world) -> None:
    settings, bucket = world
    send(settings)
    scan(settings)
    bucket.now[KEY] = (PDF, "v2")
    assert at_door(settings, upload("v2"))["pending"] is True


def test_the_older_run_stops_when_a_newer_file_replaced_it(world) -> None:
    settings, bucket = world
    send(settings)
    scan(settings)
    bucket.now[KEY] = (PDF + b"\n% newer", "v2")
    assert steps.land(settings, upload("v1"))["status"] == "superseded"
    bucket.now.clear()
    assert steps.land(settings, upload("v1"))["status"] == "superseded"
    assert get_json(settings.store, record_key("price-list")) is None


def test_an_event_without_a_version_is_refused(world) -> None:
    settings, _ = world
    with pytest.raises(Rejected, match="version"):
        at_door(settings, {k: v for k, v in upload().items() if k != "version"})


def test_the_content_decides_the_type_not_the_name(world) -> None:
    settings, bucket = world
    send(settings)
    scan(settings)
    bucket.now[KEY] = (b"MZ\x90\x00 a program", "v1")
    with pytest.raises(Rejected, match="like a PDF"):
        steps.land(settings, upload())


def test_a_refused_file_leaves_a_trail(world) -> None:
    settings, _ = world
    send(settings, "AWS:AIDASOMEBODYELSE00001")
    cause = json.dumps({"errorMessage": "the sender is not on the approved list"})
    handler.handler({"step": "fail", "state": upload(), "error": "Rejected", "cause": cause},
                    settings=settings)
    trail = {key.rsplit("/", 1)[1]: get_json(settings.store, key) for key in settings.store.keys("door/")}
    assert trail["sender.json"]["principal"] == "AIDASOMEBODYELSE00001"
    assert trail["outcome.json"]["outcome"] == "rejected"
    assert "approved list" in trail["outcome.json"]["cause"]


def refuse(settings, cause: str, event: dict | None = None) -> dict:
    """The state machine's fail step, as it calls it with the name of the error."""
    return handler.handler({"step": "fail", "state": event or upload(), "error": "DoorRefused",
                            "cause": json.dumps({"errorMessage": cause})}, settings=settings)


def test_a_virus_or_an_unknown_sender_is_not_a_quiet_success(world) -> None:
    """The state machine ends well only for ``rejected``; any other status ends in Failed: the alarm."""
    settings, _ = world
    assert refuse(settings, "the virus scan said THREATS_FOUND")["status"] == "refused"
    assert handler.handler({"step": "fail", "state": upload(), "error": "Rejected", "cause": ""},
                           settings=settings)["status"] == "rejected"


@pytest.mark.parametrize("name", ["price-list", "price list.pdf", "Price List.PDF", KEY])
def test_a_refused_upload_is_found_by_the_name_of_the_document_or_the_file(world, name) -> None:
    settings, _ = world
    send(settings, "AWS:AIDASOMEBODYELSE00001")
    refuse(settings, "the sender is not on the approved list")
    out = handler.handler({"step": "person", "action": "held", "doc_id": name}, settings=settings)
    found = out["refused_uploads"][0]
    assert (found["key"], found["version"], found["principal"]) == (KEY, "v1", "AIDASOMEBODYELSE00001")
    assert "approved list" in found["cause"] and len(out["refused_uploads"]) == 1


def test_a_file_that_was_taken_out_rings_the_alarm_when_it_comes_again(world) -> None:
    from agentic_reporting.data.ingest.blocked import block
    settings, _ = world
    send(settings)
    scan(settings)
    block(settings.store, sha256(PDF), {}, by="Asha", why="planted")
    with pytest.raises(door.DoorRefused, match="blocked"):
        steps.land(settings, upload())


def test_s3s_test_event_is_ignored(world) -> None:
    assert handler.handler({"Event": "s3:TestEvent", "Bucket": "up"}, settings=world[0])["ok"]


def test_the_environment_switches_the_door(monkeypatch) -> None:
    monkeypatch.delenv("DOCUMENT_SCREENING", raising=False)
    assert handler.door_from_env(None) is None
    monkeypatch.setenv("DOCUMENT_SCREENING", "on")
    monkeypatch.setenv("INGEST_APPROVED_SENDERS", json.dumps(APPROVED))
    assert handler.door_from_env(None).approved == APPROVED
    monkeypatch.setenv("INGEST_APPROVED_SENDERS", "")
    assert handler.door_from_env(None).approved == {}
    monkeypatch.setenv("INGEST_APPROVED_SENDERS", '["AIDA"]')
    with pytest.raises(ValueError, match="JSON"):
        handler.door_from_env(None)
