"""remote_index + DocIndex.adopt + Demo.docs: the chat's view of the ingested documents' index.
Offline: a scripted S3 client, a controllable clock, the fake embedder."""

from __future__ import annotations

import io
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from agentic_reporting import remote_index
from agentic_reporting.chat import Documents
from agentic_reporting.doc_index import DocIndex
from agentic_reporting.documents import Chunk
from agentic_reporting.embeddings import FakeEmbedder
from agentic_reporting.remote_index import CheckSchedule, IndexCache, RemoteDocs

# --- fakes -------------------------------------------------------------------------------------


class S3Error(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3:
    """One object (bytes, ETag) or none. Counts HEADs and GETs; errors can be scripted."""

    def __init__(self) -> None:
        self.obj: tuple[bytes, str] | None = None
        self.heads = self.gets = 0
        self.head_error: Exception | None = None
        self.get_error: Exception | None = None

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803  boto3's names
        self.heads += 1
        if self.head_error is not None:
            raise self.head_error
        if self.obj is None:
            raise S3Error("404")
        return {"ETag": self.obj[1]}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        self.gets += 1
        if self.get_error is not None:
            raise self.get_error
        if self.obj is None:
            raise S3Error("NoSuchKey")
        return {"ETag": self.obj[1], "Body": io.BytesIO(self.obj[0])}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Counting:
    """The fake embedder, counting every call."""

    model_id, dim = FakeEmbedder.model_id, FakeEmbedder.dim

    def __init__(self) -> None:
        self.inner = FakeEmbedder()
        self.calls = 0
        self.tokens, self.cost_usd = 0, 0.0
        self._lock = threading.Lock()

    def embed(self, texts: list[str], kind: str) -> list[list[float]]:
        with self._lock:
            self.calls += 1
        return self.inner.embed(texts, kind)

    def embed_with_cost(self, texts: list[str], kind: str) -> tuple[list[list[float]], float]:
        return self.embed(texts, kind), 0.0


class OtherModel(FakeEmbedder):
    model_id = "amazon.titan-embed-text-v2:0"


def doc_chunk(n: int, text: str | None = None, readers: list[str] | None = None) -> Chunk:
    return Chunk(id=f"doc:flyer:p1:t{n}", source="doc", title="Flyer, page 1",
                 text=text or f"Volume discount row {n}: zorbulax tandem trailers",
                 meta={"readers": readers or ["all"], "doc": "flyer"})


def own_chunk(n: int) -> Chunk:
    return Chunk(id=f"product:{n}", source="product", title=f"Product {n}",
                 text=f"Product description {n}: a light aluminium road frame")


def build(path: Path, chunks: list[Chunk], embedder: Any = None) -> bytes:
    idx = DocIndex(path, embedder or FakeEmbedder())
    try:
        idx.sync(chunks)
    finally:
        idx.close()
    return path.read_bytes()


@pytest.fixture
def baked(tmp_path):
    emb = Counting()
    idx = DocIndex(tmp_path / "baked.sqlite", emb)
    idx.sync([own_chunk(1), own_chunk(2)])
    emb.calls = 0
    yield idx, emb
    idx.close()


def vectors(idx: DocIndex) -> dict[str, list[float]]:
    return {c.id: v for c, v in idx.all()}


# --- names shared with the pipeline -------------------------------------------------------------


def test_names_equal_the_pipelines():
    from agentic_reporting.ingest import model, workspace
    assert remote_index.SOURCE == model.SOURCE
    assert remote_index.INDEX_KEY == workspace.INDEX_KEY


# --- IndexCache --------------------------------------------------------------------------------


def cache(tmp_path: Path, s3: FakeS3, clock: Clock, check: float = 300.0) -> IndexCache:
    return IndexCache("bkt", "docs/index/docs_index.sqlite", tmp_path / "local", client=s3,
                      schedule=CheckSchedule(check, clock))


def test_no_object_is_none(tmp_path):
    s3, clock = FakeS3(), Clock()
    c = cache(tmp_path, s3, clock)
    assert c.current() is None
    assert (c.state, s3.heads, s3.gets) == ("no index", 1, 0)


def test_no_right_to_read_is_none(tmp_path):
    s3 = FakeS3()
    s3.head_error = S3Error("403")
    c = cache(tmp_path, s3, Clock())
    assert c.current() is None and c.state == "not readable"


def test_download_once_then_heads_only_after_check_seconds(tmp_path):
    s3, clock = FakeS3(), Clock()
    s3.obj = (b"index-v1", '"e1"')
    c = cache(tmp_path, s3, clock)
    path, etag = c.current()
    assert etag == '"e1"' and path.read_bytes() == b"index-v1" and c.downloads == 1
    clock.t += 299
    assert c.current() == (path, etag) and (s3.heads, s3.gets) == (1, 1)
    clock.t += 1
    assert c.current() == (path, etag) and (s3.heads, s3.gets) == (2, 1)       # same ETag: no GET
    st = c.status()
    assert (st["state"], st["etag"], st["downloads"], st["checked_seconds_ago"]) == (
        "downloaded \"e1\"", '"e1"', 1, 0)
    assert st["source"] == "s3://bkt/docs/index/docs_index.sqlite"


def test_new_etag_downloads_again_and_removes_the_old_file(tmp_path):
    s3, clock = FakeS3(), Clock()
    s3.obj = (b"index-v1", '"e1"')
    c = cache(tmp_path, s3, clock)
    old, _ = c.current()
    s3.obj = (b"index-v2", '"e2"')
    clock.t += 300
    new, etag = c.current()
    assert etag == '"e2"' and new != old and new.read_bytes() == b"index-v2"
    assert not old.exists() and c.downloads == 2
    assert sorted(p.name for p in (tmp_path / "local").iterdir()) == [new.name]   # no .part left


@pytest.mark.parametrize("error", [S3Error("500"), S3Error("SlowDown"), OSError("network down")])
def test_failed_head_keeps_the_copy(tmp_path, error):
    s3, clock = FakeS3(), Clock()
    s3.obj = (b"index-v1", '"e1"')
    c = cache(tmp_path, s3, clock)
    got = c.current()
    s3.head_error = error
    clock.t += 300
    assert c.current() == got and got[0].exists()
    assert c.state.startswith("check failed")


def test_failed_download_keeps_the_copy_and_tries_again_later(tmp_path):
    s3, clock = FakeS3(), Clock()
    s3.obj = (b"index-v1", '"e1"')
    c = cache(tmp_path, s3, clock)
    got = c.current()
    s3.obj, s3.get_error = (b"index-v2", '"e2"'), S3Error("500")
    clock.t += 300
    assert c.current() == got and c.state.startswith("download failed")
    s3.get_error = None
    clock.t += 300
    assert c.current()[1] == '"e2"'


def test_object_gone_is_none(tmp_path):
    s3, clock = FakeS3(), Clock()
    s3.obj = (b"index-v1", '"e1"')
    c = cache(tmp_path, s3, clock)
    c.current()
    s3.obj = None
    clock.t += 300
    assert c.current() is None and c.state == "no index"


def test_object_gone_removes_the_local_copy(tmp_path):
    s3, clock = FakeS3(), Clock()
    s3.obj = (b"index-v1", '"e1"')
    c = cache(tmp_path, s3, clock)
    path, _ = c.current()
    s3.obj = None
    clock.t += 300
    c.current()
    assert not path.exists()


def test_state_is_logged_only_when_it_changes(tmp_path, capsys):
    s3, clock = FakeS3(), Clock()
    c = cache(tmp_path, s3, clock, check=0)
    c.current()
    c.current()
    s3.obj = (b"x", '"e1"')
    c.current()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and '"no index"' in lines[0] and "downloaded" in lines[1]


# --- DocIndex.adopt ----------------------------------------------------------------------------


def test_adopt_copies_rows_and_vectors_without_embedding(tmp_path, baked):
    idx, emb = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [doc_chunk(1), doc_chunk(2)])
    before = {c.id: c for c in idx.chunks()}
    out = idx.adopt(remote, "doc")
    assert out == {"source": "doc", "rows": 2, "deleted": 0, "added": 2, "changed": 0}
    assert emb.calls == 0
    have = {c.id: c for c in idx.chunks()}
    assert have["doc:flyer:p1:t1"] == doc_chunk(1)
    assert {k: v for k, v in have.items() if not k.startswith("doc:")} == before
    other = DocIndex(remote, FakeEmbedder())
    try:
        theirs = vectors(other)
    finally:
        other.close()
    mine = vectors(idx)
    assert all(mine[k] == theirs[k] for k in theirs)
    remote.unlink()                               # adopt left no handle open on the file (Windows)


def test_adopt_replaces_a_changed_row_and_deletes_a_gone_one(tmp_path, baked):
    idx, _ = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [doc_chunk(1), doc_chunk(2), doc_chunk(3)])
    idx.adopt(remote, "doc")
    remote2 = tmp_path / "remote2.sqlite"
    build(remote2, [doc_chunk(1, "a changed row about quuxify racks"), doc_chunk(2, readers=["finance"])])
    out = idx.adopt(remote2, "doc")
    assert (out["rows"], out["deleted"], out["changed"], out["added"]) == (2, 1, 1, 0)
    have = {c.id: c for c in idx.chunks()}
    assert "doc:flyer:p1:t3" not in have
    assert have["doc:flyer:p1:t1"].text == "a changed row about quuxify racks"
    assert have["doc:flyer:p1:t2"].meta["readers"] == ["finance"]              # restamp adopted too
    assert idx.keyword("zorbulax") == ["doc:flyer:p1:t2"]                      # old text not searchable
    assert idx.keyword("quuxify") == ["doc:flyer:p1:t1"]


def test_adopted_chunk_is_found_by_keyword_and_by_vector(tmp_path, baked):
    idx, emb = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [doc_chunk(1, "Snorkelfish tandem trailer carries two kayaks")])
    idx.adopt(remote, "doc")
    assert idx.keyword("snorkelfish") == ["doc:flyer:p1:t1"]
    qvec = FakeEmbedder().embed(["snorkelfish tandem trailer kayaks"], "query")[0]
    assert idx.vector(qvec)[0][0] == "doc:flyer:p1:t1"
    hits = idx.retrieve("Which trailer carries two kayaks? snorkelfish", k=3)
    assert hits.hits[0].chunk.id == "doc:flyer:p1:t1"
    assert hits.hits[0].keyword_rank == 1 and hits.hits[0].vector_rank == 1


def test_adopt_only_takes_the_named_source(tmp_path, baked):
    idx, _ = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [doc_chunk(1), own_chunk(9)])               # an index built with db=
    assert idx.adopt(remote, "doc")["rows"] == 1
    assert "product:9" not in {c.id for c in idx.chunks()}


def test_adopt_from_another_embedding_model_is_refused(tmp_path, baked):
    idx, _ = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [doc_chunk(1)], OtherModel())
    before = idx.chunks()
    with pytest.raises(ValueError, match="built with"):
        idx.adopt(remote, "doc")
    assert idx.chunks() == before


def test_adopt_id_clash_with_another_source_is_refused(tmp_path, baked):
    idx, _ = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [Chunk(id="product:1", source="doc", title="t", text="x"), doc_chunk(1)])
    before = idx.chunks()
    with pytest.raises(ValueError, match="another source"):
        idx.adopt(remote, "doc")
    assert idx.chunks() == before


def test_adopt_of_a_file_that_is_not_an_index_raises(tmp_path, baked):
    idx, _ = baked
    bad = tmp_path / "bad.sqlite"
    bad.write_bytes(b"this is not a sqlite file at all, just some bytes" * 50)
    with pytest.raises(sqlite3.DatabaseError):
        idx.adopt(bad, "doc")
    bad.unlink()


def test_drop_source(tmp_path, baked):
    idx, _ = baked
    remote = tmp_path / "remote.sqlite"
    build(remote, [doc_chunk(1), doc_chunk(2)])
    idx.adopt(remote, "doc")
    assert idx.drop_source("doc") == 2
    assert [c.id for c in idx.chunks()] == ["product:1", "product:2"]
    assert idx.keyword("zorbulax") == []


# --- RemoteDocs ----------------------------------------------------------------------------------


class Setup:
    def __init__(self, tmp_path: Path, baked_index: DocIndex) -> None:
        self.tmp = tmp_path
        self.s3, self.clock = FakeS3(), Clock()
        self.docs = Documents(baked_index.chunks(), None, baked_index)
        self.remote = RemoteDocs(self.docs, cache(tmp_path, self.s3, self.clock, check=60))
        self.n = 0

    def publish(self, chunks: list[Chunk] | None, raw: bytes | None = None) -> None:
        self.n += 1
        if chunks is None and raw is None:
            self.s3.obj = None
        else:
            data = raw if raw is not None else build(self.tmp / f"pub{self.n}.sqlite", chunks)
            self.s3.obj = (data, f'"e{self.n}"')
        self.clock.t += 60

    def ids(self) -> set[str]:
        return {c.id for c in self.remote.current().chunks}


@pytest.fixture
def setup(tmp_path, baked):
    return Setup(tmp_path, baked[0])


def test_remote_docs_adopts_on_first_sight_and_again_on_a_new_etag(setup, baked):
    _, emb = baked
    setup.publish([doc_chunk(1)])
    docs = setup.remote.current()
    assert docs is setup.docs
    assert {c.id for c in docs.chunks} == {"product:1", "product:2", "doc:flyer:p1:t1"}
    assert setup.remote.status()["rows"] == 1 and setup.remote.status()["adopted"] == '"e1"'
    setup.publish([doc_chunk(1), doc_chunk(2)])
    assert "doc:flyer:p1:t2" in setup.ids()
    assert setup.remote.status()["adopted"] == '"e2"' and emb.calls == 0


def test_remote_docs_drops_the_rows_when_the_object_disappears(setup):
    setup.publish([doc_chunk(1)])
    assert "doc:flyer:p1:t1" in setup.ids()
    setup.publish(None)
    assert setup.ids() == {"product:1", "product:2"}
    assert setup.remote.status()["adopted"] is None and setup.remote.status()["rows"] == 0
    assert setup.docs.index.keyword("zorbulax") == []


def test_remote_docs_survives_a_corrupt_file_and_does_not_retry_it(setup, monkeypatch, capsys):
    setup.publish([doc_chunk(1)])
    setup.ids()
    calls = []
    real = setup.docs.index.adopt
    monkeypatch.setattr(setup.docs.index, "adopt", lambda *a: calls.append(a) or real(*a))
    setup.publish(None, raw=b"garbage, not a database" * 100)
    assert setup.ids() == {"product:1", "product:2", "doc:flyer:p1:t1"}       # the rows it had
    assert setup.remote.status()["error"] and len(calls) == 1
    for _ in range(3):
        setup.clock.t += 60
        setup.ids()
    assert len(calls) == 1                                    # not retried on every question
    assert setup.docs.index.retrieve("zorbulax trailers", k=2).hits     # the chat still searches
    setup.publish([doc_chunk(2)])
    assert "doc:flyer:p1:t2" in setup.ids() and setup.remote.status()["error"] is None
    assert len(list((setup.tmp / "local").iterdir())) == 1               # the corrupt copy is gone
    assert "adopt failed" in capsys.readouterr().out


def test_remote_docs_without_an_index_returns_the_baked_docs_unchanged(setup, monkeypatch):
    calls = []
    monkeypatch.setattr(setup.docs.index, "adopt", lambda *a: calls.append(a))
    monkeypatch.setattr(setup.docs.index, "drop_source", lambda *a: calls.append(a))
    before = list(setup.docs.chunks)
    assert setup.remote.current() is setup.docs
    assert setup.docs.chunks == before and calls == []


def test_remote_docs_with_no_documents_route_asks_nothing(tmp_path):
    s3 = FakeS3()
    assert RemoteDocs(None, cache(tmp_path, s3, Clock())).current() is None
    plain = Documents([own_chunk(1)], None)                  # mode "all": no index to add to
    assert RemoteDocs(plain, cache(tmp_path, s3, Clock())).current() is plain
    assert s3.heads == 0


def test_remote_docs_rejected_model_keeps_the_chat(setup):
    setup.publish(None, raw=build(setup.tmp / "other.sqlite", [doc_chunk(1)], OtherModel()))
    assert setup.ids() == {"product:1", "product:2"}
    assert "built with" in setup.remote.status()["error"]


def test_from_env(monkeypatch, tmp_path):
    monkeypatch.delenv("ARTIFACTS_BUCKET", raising=False)
    assert remote_index.from_env(object()) is None
    monkeypatch.setenv("ARTIFACTS_BUCKET", "aref-dev-artifacts")
    assert remote_index.from_env(None) is None
    monkeypatch.setenv("DOCS_INDEX_LOCAL", str(tmp_path / "x"))
    monkeypatch.setenv("DOCS_INDEX_CHECK_SECONDS", "15")
    rd = remote_index.from_env("baked")
    assert rd.baked == "baked"
    assert (rd.cache.bucket, rd.cache.key) == ("aref-dev-artifacts", "docs/index/docs_index.sqlite")
    assert rd.cache.folder == tmp_path / "x" and rd.cache.check_seconds == 15.0
    monkeypatch.setenv("DOCS_PREFIX", "other/")
    assert remote_index.from_env("b").cache.key == "other/index/docs_index.sqlite"


# --- Demo.docs ---------------------------------------------------------------------------------


@pytest.fixture
def demo(tmp_path):
    from test_chat import SCHEMA

    from agentic_reporting.demo_api import Demo, DemoSetup, MemoryBudget
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    return Demo(DemoSetup(db, "fake", "fake", MemoryBudget(10, 1.0), workdir=tmp_path / "work"))


class StandIn:
    def __init__(self) -> None:
        self.baked: Any = None
        self.calls = 0

    def current(self) -> Any:
        self.calls += 1
        return ("view", self.calls)

    def status(self) -> dict[str, Any]:
        return {"state": "stand-in"}


def test_demo_docs_property_and_setter(demo):
    assert demo.remote_docs is None and demo.docs is demo._docs
    demo.docs = "replaced"
    assert demo._docs == "replaced" and demo.docs == "replaced"
    stand_in = StandIn()
    demo.remote_docs = stand_in
    assert demo.docs == ("view", 1) and demo.docs == ("view", 2)        # consulted per access
    demo.docs = "again"
    assert demo._docs == "again" and stand_in.baked == "again"


def test_demo_docs_setter_readopts_into_the_new_baked_index(demo, setup, tmp_path):
    setup.publish([doc_chunk(1)])
    demo.remote_docs = setup.remote
    assert "doc:flyer:p1:t1" in {c.id for c in demo.docs.chunks}
    fresh = DocIndex(tmp_path / "fresh.sqlite", FakeEmbedder())
    try:
        fresh.sync([own_chunk(1)])
        demo.docs = Documents(fresh.chunks(), None, fresh)
        assert "doc:flyer:p1:t1" in {c.id for c in demo.docs.chunks}
    finally:
        fresh.close()


def test_cloud_health_reports_the_document_index(tmp_path, monkeypatch):
    from test_chat import SCHEMA

    from agentic_reporting.cloud_api import CloudApp
    from agentic_reporting.demo_api import DemoSetup, MemoryBudget
    monkeypatch.delenv("ARTIFACTS_BUCKET", raising=False)
    monkeypatch.delenv("NEPTUNE_GRAPH_ID", raising=False)
    db = tmp_path / "aw.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    app = CloudApp(DemoSetup(db, "fake", "fake", MemoryBudget(10, 1.0), workdir=tmp_path / "work"))
    assert app.remote_docs is None and app.health()[1]["document_index"] is None
    app.remote_docs = StandIn()
    assert app.health()[1]["document_index"] == {"state": "stand-in"}
