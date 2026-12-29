"""ingest.workspace: the store the pipeline keeps its work in. A folder and S3 (moto) behave the
same; key helpers refuse bad ids. Offline."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_reporting.data.documents import Chunk
from agentic_reporting.data.ingest import workspace as ws
from agentic_reporting.data.ingest.model import Quarantined


@pytest.fixture
def s3_env(monkeypatch):
    """Fake credentials and region, and moto's mock on: a real AWS call is impossible."""
    moto = pytest.importorskip("moto", reason="moto not installed (pip install -e '.[dev]')")
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        yield


def _s3_store() -> ws.S3Store:
    import boto3
    client = boto3.client("s3", region_name="us-east-1")
    client.create_bucket(Bucket="ingest-bucket")
    client.put_object(Bucket="ingest-bucket", Key="outside.txt", Body=b"not ours")
    return ws.S3Store("ingest-bucket", "docs", client=client)


@pytest.fixture(params=["local", "s3"])
def store(request, tmp_path):
    if request.param == "local":
        return ws.LocalStore(tmp_path / "store")
    request.getfixturevalue("s3_env")
    return _s3_store()


# --- delete, prefix, bad keys -----------------------------------------------------------------


def test_delete_removes_and_is_idempotent(store):
    store.put("chunks/a.jsonl", b"x", ws.JSONL)
    store.delete("chunks/a.jsonl")
    assert store.get("chunks/a.jsonl") is None and not store.exists("chunks/a.jsonl")
    store.delete("chunks/a.jsonl")                         # absent: no error
    assert store.keys("chunks/") == []


def test_s3_store_keeps_to_its_prefix(s3_env):
    s = _s3_store()
    s.put("records/a.json", b"{}", ws.JSON)
    assert s.keys() == ["records/a.json"]                  # outside.txt is not ours
    head = s.client.head_object(Bucket="ingest-bucket", Key="docs/records/a.json")
    assert head["ContentType"] == ws.JSON


def test_a_bad_key_is_refused(store):
    for bad in ("../escape", "a//b", "/abs"):
        with pytest.raises(ValueError):
            store.put(bad, b"x", "x")
        with pytest.raises(ValueError):
            store.delete(bad)


# --- key helpers ------------------------------------------------------------------------------


@pytest.mark.parametrize("doc_id", ["", "A", "-a", "a/b", "../x", "a_b", "a.b", "a b", "é", "x" * 129])
def test_key_helpers_refuse_bad_doc_ids(doc_id):
    for helper in (ws.record_key, ws.chunks_key, ws.quarantine_key, ws.graph_key):
        with pytest.raises(ValueError):
            helper(doc_id)
    with pytest.raises(ValueError):
        ws.work_key(doc_id, "0" * 64, "source.pdf")


def test_key_helpers_shapes():
    sha = "ab" * 32
    assert ws.work_key("price-list", sha, "parsed.json") == f"work/price-list/{sha[:12]}/parsed.json"
    assert ws.record_key("a") == "records/a.json"
    assert ws.chunks_key("x" * 128) == f"chunks/{'x' * 128}.jsonl"
    assert ws.quarantine_key("p-1") == "quarantine/p-1.jsonl"
    assert ws.graph_key("p-1") == "graph/p-1.jsonl"
    assert ws.image_key(sha) == f"images/{sha}.png"


# --- typed reads and writes -------------------------------------------------------------------


def test_json_round_trip(store):
    obj = {"b": [1, 2.5, None], "a": "café ₹ 2,294.99", "nested": {"x": True}}
    ws.put_json(store, "records/a.json", obj)
    assert ws.get_json(store, "records/a.json") == obj
    assert ws.get_json(store, "records/none.json") is None


def _chunks() -> list[Chunk]:
    return [Chunk(id="doc:a:p1:t0", source="doc", title="Price list, page 1", text="Bike £ 15.\nLine two",
                  entities={"DimProduct.ModelName": "Mountain-200"},
                  meta={"readers": ["all"], "box": [0.1, 0.2, 0.9, 0.5], "confirmed": True,
                        "mentions": {"DimProduct.ModelName": ["Mountain-200"]}, "page": 1}),
            Chunk(id="doc:a:p2:tb1", source="doc", title="T", text="x")]


def test_chunk_round_trip_keeps_meta_and_entities(store):
    ws.put_chunks(store, "chunks/a.jsonl", _chunks())
    assert ws.get_chunks(store, "chunks/a.jsonl") == _chunks()
    got = ws.get_chunks(store, "chunks/a.jsonl")[0]
    assert got.hash == _chunks()[0].hash


def test_empty_chunk_and_quarantine_files(store):
    ws.put_chunks(store, "chunks/a.jsonl", [])
    ws.put_quarantine(store, "quarantine/a.jsonl", [])
    assert store.get("chunks/a.jsonl") == b""
    assert ws.get_chunks(store, "chunks/a.jsonl") == []
    assert ws.get_quarantine(store, "quarantine/a.jsonl") == []
    assert ws.get_chunks(store, "chunks/none.jsonl") == []


def test_quarantine_round_trip(store):
    items = [Quarantined(id="doc:a:p1:t0", reason="pii", detail="email j***@a***.example",
                         title="T", meta={"page": 1, "readers": ["finance"]}),
             Quarantined(id="doc:a:p1:t1", reason="injection", detail="ignore all")]
    ws.put_quarantine(store, "quarantine/a.jsonl", items)
    assert ws.get_quarantine(store, "quarantine/a.jsonl") == items


# --- open_store, default_url ------------------------------------------------------------------


def test_open_store_forms(tmp_path):
    s3 = ws.open_store("s3://bkt/docs")
    assert isinstance(s3, ws.S3Store) and (s3.bucket, s3.prefix) == ("bkt", "docs/")
    bare = ws.open_store("s3://bkt")
    assert isinstance(bare, ws.S3Store) and bare.prefix == ""
    local = ws.open_store(str(tmp_path / "f"))
    assert isinstance(local, ws.LocalStore) and local.root == tmp_path / "f"
    rel = ws.open_store("file://rel/dir")
    assert isinstance(rel, ws.LocalStore) and rel.root == Path("rel/dir")


def test_open_store_file_url_with_an_absolute_path(tmp_path):
    s = ws.open_store("file:///" + tmp_path.as_posix().lstrip("/"))
    assert s.root.resolve() == tmp_path.resolve()


def test_default_url_order(monkeypatch):
    monkeypatch.delenv("INGEST_STORE", raising=False)
    monkeypatch.delenv("ARTIFACTS_BUCKET", raising=False)
    assert Path(ws.default_url()) == Path(".agentic_reporting") / "ingest"
    monkeypatch.setenv("ARTIFACTS_BUCKET", "aref-dev-artifacts")
    assert ws.default_url() == "s3://aref-dev-artifacts/docs"
    monkeypatch.setenv("INGEST_STORE", "s3://other/prefix")
    assert ws.default_url() == "s3://other/prefix"
    monkeypatch.setenv("INGEST_STORE", "")                  # empty is unset
    assert ws.default_url() == "s3://aref-dev-artifacts/docs"
