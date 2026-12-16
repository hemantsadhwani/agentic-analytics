"""ingest.workspace: the store the pipeline keeps its work in. A folder and S3 (moto) behave the
same; the conditional write loses a race cleanly; key helpers refuse bad ids. Offline."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_reporting.documents import Chunk
from agentic_reporting.ingest import workspace as ws
from agentic_reporting.ingest.model import Quarantined, sha256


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


# --- get_with_tag, put_if, delete -------------------------------------------------------------


def test_get_with_tag_absent_is_none(store):
    assert store.get_with_tag("index/docs_index.sqlite") is None


def test_get_with_tag_returns_bytes_and_a_tag_that_changes_with_the_bytes(store):
    store.put("index/a.bin", b"one", "application/octet-stream")
    data, tag = store.get_with_tag("index/a.bin")
    assert data == b"one" and tag
    store.put("index/a.bin", b"two", "application/octet-stream")
    data2, tag2 = store.get_with_tag("index/a.bin")
    assert data2 == b"two" and tag2 != tag


def test_local_tag_is_the_sha256_of_the_bytes(tmp_path):
    s = ws.LocalStore(tmp_path / "s")
    s.put("x/y.json", b"{}", ws.JSON)
    assert s.get_with_tag("x/y.json") == (b"{}", sha256(b"{}"))


def test_put_if_create_only_when_absent(store):
    assert store.put_if("index/a.bin", b"first", "x", tag=None) is True
    assert store.get("index/a.bin") == b"first"
    assert store.put_if("index/a.bin", b"second", "x", tag=None) is False
    assert store.get("index/a.bin") == b"first"


def test_put_if_replace_only_if_unchanged(store):
    store.put("index/a.bin", b"v1", "x")
    _, tag = store.get_with_tag("index/a.bin")
    assert store.put_if("index/a.bin", b"v2", "x", tag=tag) is True
    assert store.get("index/a.bin") == b"v2"
    # The old tag is stale now: the write is refused and v2 stays.
    assert store.put_if("index/a.bin", b"v3", "x", tag=tag) is False
    assert store.get("index/a.bin") == b"v2"


def test_lost_race_returns_false_and_keeps_the_winners_bytes(store):
    store.put("index/a.bin", b"base", "x")
    _, tag_a = store.get_with_tag("index/a.bin")
    _, tag_b = store.get_with_tag("index/a.bin")
    assert tag_a == tag_b
    assert store.put_if("index/a.bin", b"writer B", "x", tag=tag_b) is True      # B wins
    assert store.put_if("index/a.bin", b"writer A", "x", tag=tag_a) is False     # A lost
    assert store.get("index/a.bin") == b"writer B"


def test_both_creators_race_only_one_wins(store):
    assert [store.put_if("index/a.bin", w, "x", tag=None) for w in (b"A", b"B")] == [True, False]
    assert store.get("index/a.bin") == b"A"


def test_put_if_with_a_tag_on_an_absent_object_is_false_on_a_folder(tmp_path):
    s = ws.LocalStore(tmp_path / "s")
    assert s.put_if("index/a.bin", b"x", "x", tag="deadbeef") is False
    assert s.get("index/a.bin") is None


def test_put_if_with_a_tag_on_an_absent_object_is_false_on_s3(s3_env):
    s = _s3_store()
    s.put("index/a.bin", b"x", "x")
    _, tag = s.get_with_tag("index/a.bin")
    s.delete("index/a.bin")
    assert s.put_if("index/a.bin", b"y", "x", tag=tag) is False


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


def test_s3_conditional_write_refuses_a_bad_key_like_the_folder_does(s3_env):
    s = _s3_store()
    with pytest.raises(ValueError):
        s.put_if("../escape", b"x", "x", tag=None)


def test_local_conditional_write_refuses_a_bad_key(tmp_path):
    s = ws.LocalStore(tmp_path / "s")
    for bad in ("../escape", "a//b", "/abs"):
        with pytest.raises(ValueError):
            s.put_if(bad, b"x", "x", tag=None)
        with pytest.raises(ValueError):
            s.get_with_tag(bad)
        with pytest.raises(ValueError):
            s.delete(bad)


# --- S3Store.put_if against a scripted client ---------------------------------------------------


class _Exceptions:
    class NoSuchKey(Exception):
        pass


class ScriptedS3:
    """Only what S3Store.put_if needs: put_object, raising the error it was given."""

    exceptions = _Exceptions

    def __init__(self, code: str | None = None) -> None:
        self.code = code
        self.calls: list[dict] = []

    def put_object(self, **kw):
        from botocore.exceptions import ClientError
        self.calls.append(kw)
        if self.code:
            raise ClientError({"Error": {"Code": self.code, "Message": "no"}}, "PutObject")
        return {"ETag": '"abc"'}


@pytest.mark.parametrize("code", ["PreconditionFailed", "ConditionalRequestConflict", "412", "409"])
def test_s3_put_if_lost_race_codes_return_false(code):
    pytest.importorskip("botocore")
    client = ScriptedS3(code)
    s = ws.S3Store("bkt", "docs", client=client)
    assert s.put_if("index/docs_index.sqlite", b"x", "x", tag='"etag-1"') is False
    assert client.calls[0]["IfMatch"] == '"etag-1"' and "IfNoneMatch" not in client.calls[0]
    assert client.calls[0]["Key"] == "docs/index/docs_index.sqlite"


def test_s3_put_if_create_sends_if_none_match():
    pytest.importorskip("botocore")
    client = ScriptedS3()
    assert ws.S3Store("bkt", "", client=client).put_if("a/b", b"x", "t", tag=None) is True
    assert client.calls[0]["IfNoneMatch"] == "*" and "IfMatch" not in client.calls[0]


def test_s3_put_if_other_errors_propagate():
    pytest.importorskip("botocore")
    from botocore.exceptions import ClientError
    with pytest.raises(ClientError):
        ws.S3Store("bkt", "docs", client=ScriptedS3("AccessDenied")).put_if("a/b", b"x", "t", tag=None)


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
