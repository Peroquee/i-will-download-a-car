"""The JSON helpers the search adapters share (#92-#94)."""

from __future__ import annotations

import time

import pytest

from ytp.safefetch import Fetched, FetchError
from ytp.search.adapters._http import get_json, post_json
from ytp.search.base import SourceError


class FakeFetcher:
    def __init__(self, body: bytes = b'{"ok":1}', error: Exception | None = None):
        self.body = body
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return Fetched(url, "application/json", self.body, len(self.body))


def deadline(seconds: float = 5.0) -> float:
    return time.monotonic() + seconds


def test_get_json_goes_through_the_safe_fetcher_as_json():
    fetcher = FakeFetcher()
    assert get_json(
        fetcher, "https://api.example/x", user_agent="youtube-premium (test)", deadline=deadline()
    ) == {"ok": 1}
    ((url, kwargs),) = fetcher.calls
    assert url == "https://api.example/x"
    assert kwargs["kind"] == "json"
    assert kwargs["user_agent"] == "youtube-premium (test)"
    assert kwargs["deadline_seconds"] > 0
    assert kwargs["require_https"] is True


def test_post_json_sends_a_text_plain_json_body():
    fetcher = FakeFetcher()
    assert post_json(
        fetcher,
        "https://api.example/query",
        {"queries": [{"fields": ["title"], "query": "x"}]},
        user_agent="youtube-premium (test)",
        deadline=deadline(),
    ) == {"ok": 1}
    ((_, kwargs),) = fetcher.calls
    assert kwargs["method"] == "POST"
    assert kwargs["content_type"] == "text/plain"
    assert kwargs["body"] == b'{"queries":[{"fields":["title"],"query":"x"}]}'


def test_an_answer_that_is_not_json_is_a_source_error():
    with pytest.raises(SourceError) as error:
        get_json(
            FakeFetcher(b"<html>no</html>"),
            "https://api.example/x",
            user_agent="ua",
            deadline=deadline(),
        )
    assert "not JSON" in str(error.value)


def test_an_answer_that_is_not_utf8_is_a_source_error():
    with pytest.raises(SourceError) as error:
        get_json(
            FakeFetcher(b"\xff\xfe{}"),
            "https://api.example/x",
            user_agent="ua",
            deadline=deadline(),
        )
    assert "not UTF-8" in str(error.value)


def test_a_fetch_error_keeps_its_readable_message():
    with pytest.raises(SourceError) as error:
        get_json(
            FakeFetcher(error=FetchError("temporary", "api.example answered HTTP 429; try later")),
            "https://api.example/x",
            user_agent="ua",
            deadline=deadline(),
        )
    assert "try later" in str(error.value)


def test_a_404_can_mean_an_empty_search_for_an_api_that_signals_it_that_way():
    fetcher = FakeFetcher(error=FetchError("not_found", "api.example answered: not found"))
    assert (
        get_json(
            fetcher,
            "https://api.example/x",
            user_agent="ua",
            deadline=deadline(),
            not_found_empty=True,
        )
        == {}
    )
    with pytest.raises(SourceError):
        get_json(fetcher, "https://api.example/x", user_agent="ua", deadline=deadline())


def test_an_expired_deadline_never_calls_the_source():
    fetcher = FakeFetcher()
    with pytest.raises(SourceError) as error:
        get_json(fetcher, "https://api.example/x", user_agent="ua", deadline=time.monotonic() - 1)
    assert "did not answer in time" in str(error.value)
    assert fetcher.calls == []
