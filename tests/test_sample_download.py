"""The sample download waits and tries again when the site is busy, and only then."""

import hashlib
import io
import urllib.error

import pytest

from samples import load_adventureworks as loader

NAME = "DimCurrency.csv"
BODY = b"1|AFA|Afghani"


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(loader.BASE + NAME, code, "no", None, None)


@pytest.fixture
def site(monkeypatch, tmp_path):
    """Call it with the site's answers in order: an error to raise, or bytes to return."""
    calls: list[str] = []

    def answers(*replies):
        left = list(replies)

        def urlopen(url, timeout):
            calls.append(url)
            reply = left.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return io.BytesIO(reply)

        monkeypatch.setattr(loader.urllib.request, "urlopen", urlopen)
        return calls

    monkeypatch.setattr(loader, "CACHE", tmp_path)
    monkeypatch.setattr(loader.time, "sleep", lambda seconds: None)
    monkeypatch.setitem(loader.SHA256, NAME, hashlib.sha256(BODY).hexdigest())
    return answers


def test_a_busy_site_is_asked_again(site):
    calls = site(_http_error(503), urllib.error.URLError("reset"), BODY)
    assert loader.fetch(NAME, offline=False).read_bytes() == BODY
    assert len(calls) == 3


def test_a_missing_file_is_not_asked_again(site):
    calls = site(_http_error(404), BODY)
    with pytest.raises(urllib.error.HTTPError):
        loader.fetch(NAME, offline=False)
    assert len(calls) == 1


def test_it_gives_up_after_the_last_try(site):
    calls = site(*[_http_error(503)] * loader.TRIES)
    with pytest.raises(urllib.error.HTTPError):
        loader.fetch(NAME, offline=False)
    assert len(calls) == loader.TRIES
    assert not (loader.CACHE / NAME).exists()
