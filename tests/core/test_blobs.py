"""File storage: a local folder and S3 (moto) behave the same; unsafe keys are refused."""

from __future__ import annotations

import os

import pytest

from agentic_reporting.core.blobs import LocalBlobs, S3Blobs, check_key, open_blobs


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


@pytest.fixture(params=["local", "s3"])
def blobs(request, tmp_path):
    if request.param == "local":
        yield LocalBlobs(tmp_path / "blobs")
    elif os.environ.get("TEST_S3_BUCKET"):
        # A real bucket, made and deleted by whoever runs this. A fresh prefix per test.
        import uuid

        import boto3
        client = boto3.client("s3")
        client.put_object(Bucket=os.environ["TEST_S3_BUCKET"], Key="outside.txt", Body=b"not ours")
        yield S3Blobs(os.environ["TEST_S3_BUCKET"], prefix=f"t-{uuid.uuid4().hex[:8]}/", client=client)
    else:
        request.getfixturevalue("s3_env")
        import boto3
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="reports-bucket")
        client.put_object(Bucket="reports-bucket", Key="outside.txt", Body=b"not ours")
        yield S3Blobs("reports-bucket", prefix="team/", client=client)


def test_put_get_exists_keys(blobs):
    assert blobs.get("reports/a.html") is None and not blobs.exists("reports/a.html")
    loc = blobs.put("reports/2026-11/a.html", b"<h1>hi</h1>", "text/html")
    assert "reports/2026-11/a.html" in loc.replace("\\", "/")
    blobs.put("reports/2026-11/b.png", b"\x89PNG\x00\xff", "image/png")
    blobs.put("previews/x.txt", b"", "text/plain")
    assert blobs.get("reports/2026-11/a.html") == b"<h1>hi</h1>"
    assert blobs.get("reports/2026-11/b.png") == b"\x89PNG\x00\xff"          # bytes, exactly
    assert blobs.get("previews/x.txt") == b"" and blobs.exists("previews/x.txt")
    assert blobs.keys() == ["previews/x.txt", "reports/2026-11/a.html", "reports/2026-11/b.png"]
    assert blobs.keys("reports/") == ["reports/2026-11/a.html", "reports/2026-11/b.png"]
    assert blobs.keys("nothing/") == []
    blobs.put("reports/2026-11/a.html", b"v2", "text/html")                  # overwrite
    assert blobs.get("reports/2026-11/a.html") == b"v2"


def test_s3_location_and_prefix(s3_env):
    import boto3
    client = boto3.client("s3", region_name="us-east-1")
    client.create_bucket(Bucket="bkt")
    s = S3Blobs("bkt", prefix="team", client=client)
    assert s.put("r/a.html", b"x", "text/html") == "s3://bkt/team/r/a.html"
    head = client.head_object(Bucket="bkt", Key="team/r/a.html")
    assert head["ContentType"] == "text/html"


BAD_KEYS = ["../x", "a/../../x", "..", ".", "/etc/passwd", "a//b", "a/", "", "C:/x", "C:\\x",
            "a\\b", "a b", "a?b", "ü.txt", "a/./b", "x" * 513, None]


@pytest.mark.parametrize("key", BAD_KEYS)
def test_traversal_and_bad_keys_refused(blobs, key):
    with pytest.raises(ValueError, match="bad blob key"):
        blobs.put(key, b"x", "text/plain")
    with pytest.raises(ValueError, match="bad blob key"):
        blobs.get(key)
    with pytest.raises(ValueError, match="bad blob key"):
        blobs.exists(key)


def test_traversal_writes_nothing_outside(tmp_path):
    root = tmp_path / "blobs"
    b = LocalBlobs(root)
    for key in ("../escape.txt", "../../escape.txt", str(tmp_path / "abs.txt")):
        with pytest.raises(ValueError):
            b.put(key, b"x", "text/plain")
    assert not (tmp_path / "escape.txt").exists() and not (tmp_path / "abs.txt").exists()


def test_bad_prefix_refused(blobs):
    for prefix in ("../", "/abs", "a//"):
        with pytest.raises(ValueError):
            blobs.keys(prefix)


def test_check_key_good():
    assert check_key("reports/2026-11/mbr.v2.html") == "reports/2026-11/mbr.v2.html"
    assert check_key("", prefix=True) == ""
    assert check_key("reports/", prefix=True) == "reports/"


def test_open_blobs(tmp_path, monkeypatch):
    monkeypatch.delenv("BLOB_STORE", raising=False)
    d = open_blobs()
    assert isinstance(d, LocalBlobs) and d.root.as_posix() == ".agentic_reporting/blobs"
    f = open_blobs(f"file:///{tmp_path.as_posix().lstrip('/')}")
    assert isinstance(f, LocalBlobs) and f.root.resolve() == tmp_path.resolve()
    s = open_blobs("s3://bucket/some/prefix")
    assert isinstance(s, S3Blobs) and (s.bucket, s.prefix, s._client) == ("bucket", "some/prefix/", None)
    monkeypatch.setenv("BLOB_STORE", "s3://other")
    assert open_blobs().bucket == "other"
    for bad in ("ftp://x", "s3://", "file://"):
        with pytest.raises(ValueError, match="unknown blob store URL"):
            open_blobs(bad)


def test_put_new_never_replaces_a_file(blobs):
    assert blobs.put_new("names/000001.json", b"one", "application/json") is True
    assert blobs.put_new("names/000001.json", b"two", "application/json") is False
    assert blobs.get("names/000001.json") == b"one"
    assert blobs.keys("names/") == ["names/000001.json"]


def test_replace_writes_only_over_what_was_read(blobs):
    assert blobs.replace("live.json", b"1", "application/json", None) is True
    assert blobs.replace("live.json", b"2", "application/json", None) is False       # it exists now
    assert blobs.replace("live.json", b"2", "application/json", b"0") is False       # somebody changed it
    assert blobs.replace("live.json", b"2", "application/json", b"1") is True
    assert blobs.get("live.json") == b"2"
