"""The Podcast Index search adapter (issue #136): contract, hostile input, paperwork and the key.

The fixtures under tests/fixtures/search/podcastindex/ are hand-written from the documented answer
shapes (the API needs the owner's key; see the fixtures README). A fake fetcher hands them back
verbatim. Every key and secret in this file is a made-up value. No test uses the network.
"""

# ruff: noqa: E501

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from ytp.safefetch import Fetched, FetchError
from ytp.search import REGISTRY, AdapterContext, find
from ytp.search.adapters import podcastindex as pi
from ytp.search.base import EpisodeSource, InvalidItemId, SourceAdapter, SourceError

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "search" / "podcastindex"
KEY = "FAKEKEY12345"
SECRET = "fake-secret-$#^value"
NOW = 1_763_100_000.0


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def deadline(seconds: float = 5.0) -> float:
    return time.monotonic() + seconds


class FakeFetcher:
    """The SafeFetcher stand-in: one recorded answer (or an error) and a log of every call."""

    def __init__(self, answer=None, *, error: Exception | None = None):
        self.answer = answer
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        body = json.dumps(self.answer).encode()
        return Fetched(url, "application/json", body, len(body))


def adapter(fetcher: FakeFetcher, *, key: str = KEY, secret: str = SECRET):
    settings = SimpleNamespace(
        podcastindex_api_key=key,
        podcastindex_api_secret=secret,
        podcastindex_configured=bool(key and secret),
    )
    return pi.PodcastIndexAdapter(
        AdapterContext(settings=settings, fetcher=fetcher), clock=lambda: NOW
    )


# --- the paperwork ---------------------------------------------------------------------------------


def test_the_spec_is_the_reviewed_paperwork():
    spec = pi.SPEC
    assert spec.name == "podcastindex"
    assert spec.homepage.startswith("https://")
    assert spec.api_docs.startswith("https://")
    assert spec.terms_url.startswith("https://")
    assert "public podcast feeds" in spec.legal_basis
    assert spec.kinds == ("podcast",)
    assert spec.default_target == "podcast"
    assert spec.max_hits == 100
    assert spec.rate_limit_per_second > 0
    assert spec.user_agent.startswith("youtube-premium/")
    assert "Podcast Index" in spec.user_agent
    assert spec.thumbnail_any_host


def test_the_source_is_registered_and_is_a_source_and_an_episode_source():
    entry = find("podcastindex")
    assert entry is not None
    assert entry in REGISTRY
    assert entry.unavailable is pi.unavailable
    built = entry.factory(AdapterContext(settings=SimpleNamespace(), fetcher=FakeFetcher({})))
    assert isinstance(built, SourceAdapter)
    assert isinstance(built, EpisodeSource)


def test_without_both_credentials_the_source_is_unavailable_never_an_error():
    assert pi.unavailable(SimpleNamespace(podcastindex_configured=False)) == "api_key_missing"
    assert pi.unavailable(SimpleNamespace()) == "api_key_missing"
    assert pi.unavailable(SimpleNamespace(podcastindex_configured=True)) is None


# --- the request ------------------------------------------------------------------------------------


def test_the_auth_headers_are_the_documented_three():
    headers = auth_headers = pi.auth_headers(KEY, SECRET, NOW)
    expected = hashlib.sha1(f"{KEY}{SECRET}{int(NOW)}".encode()).hexdigest()
    assert auth_headers == {
        "X-Auth-Date": str(int(NOW)),
        "X-Auth-Key": KEY,
        "Authorization": expected,
    }
    assert set(headers) == {"X-Auth-Date", "X-Auth-Key", "Authorization"}


def test_a_search_asks_the_documented_endpoint_with_the_headers_bound_to_the_api_host():
    fetcher = FakeFetcher(load("search.json"))
    adapter(fetcher).search("open source", 10, deadline())
    ((url, kwargs),) = fetcher.calls
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "https://api.podcastindex.org/api/1.0/search/byterm"
    )
    assert parse_qs(parts.query) == {"q": ["open source"], "max": ["10"]}
    assert kwargs["kind"] == "json"
    assert kwargs["user_agent"] == pi.USER_AGENT
    assert kwargs["extra_headers_host"] == "api.podcastindex.org"
    assert kwargs["extra_headers"] == pi.auth_headers(KEY, SECRET, NOW)
    assert kwargs["require_https"] is True


def test_the_query_is_url_encoded_and_cannot_add_parameters():
    fetcher = FakeFetcher({"feeds": []})
    adapter(fetcher).search("a&max=999&id=1 #x", 5, deadline())
    query = parse_qs(urlsplit(fetcher.calls[0][0]).query)
    assert query["q"] == ["a&max=999&id=1 #x"]
    assert query["max"] == ["5"]


def test_the_episodes_call_names_the_feed_id_and_takes_the_full_text():
    fetcher = FakeFetcher(load("episodes.json"))
    adapter(fetcher).episodes("920001", 0, 5, deadline())
    url = fetcher.calls[0][0]
    parts = urlsplit(url)
    assert parts.path == "/api/1.0/episodes/byfeedid"
    assert parse_qs(parts.query, keep_blank_values=True)["id"] == ["920001"]
    assert parse_qs(parts.query, keep_blank_values=True)["max"] == ["5"]
    assert "fulltext" in parts.query


# --- the hits -----------------------------------------------------------------------------------------


def test_the_recorded_search_gives_shows_and_skips_the_unusable_ones():
    hits = adapter(FakeFetcher(load("search.json"))).search("open source", 10, deadline())
    # the dead show, the one without an id and the one without a title are not hits
    assert [hit.item_id for hit in hits] == ["920001", "920002", "920003", "920005", "920006"]
    first = hits[0]
    assert first.source == "podcastindex"
    assert first.kind == "podcast"
    assert first.title == "The Open Source Hour"
    assert first.suggested_target == "podcast"
    assert first.suggested_metadata == {"title": "The Open Source Hour", "author": "Example Audio"}
    assert first.page_url == "https://podcastindex.org/podcast/920001"
    assert first.feed_url == "https://feeds.example.org/show920001.xml"
    assert first.thumbnail_url == "https://cdn.example.org/art/920001-600.jpg"
    assert first.episode_count == 40 + 920001
    assert first.published == 1762900000 + 920001
    # markup is stripped, entities decoded, blocks become spaces
    assert first.description == "Weekly talk about free software. New every Friday & some Mondays."


def test_a_hit_tells_the_page_it_can_be_subscribed_and_opened_but_never_where():
    hit = adapter(FakeFetcher(load("search.json"))).search("x", 10, deadline())[0]
    data = hit.as_dict()
    assert data["subscribe"] == "podcast"
    assert data["episodes"] is True
    assert data["thumb"] is True
    assert data["kind"] == "podcast"
    text = json.dumps(data)
    assert "feeds.example.org" not in text
    assert "cdn.example.org" not in text
    assert "feed_url" not in data
    assert "thumbnail_url" not in data


def test_an_http_picture_is_upgraded_to_https_and_a_missing_one_is_empty():
    hits = {
        h.item_id: h for h in adapter(FakeFetcher(load("search.json"))).search("x", 10, deadline())
    }
    assert hits["920003"].thumbnail_url == "https://cdn.example.org/old/3.png"
    assert hits["920003"].episode_count == 12


def test_the_description_is_plain_text_of_at_most_300_characters():
    hits = {
        h.item_id: h for h in adapter(FakeFetcher(load("search.json"))).search("x", 10, deadline())
    }
    assert len(hits["920005"].description) == 300
    assert hits["920005"].description.endswith("…")
    assert hits["920005"].suggested_metadata["author"] == "Orbit Media"  # ownerName when no author


def test_a_hostile_answer_leaves_only_safe_hits():
    hits = adapter(FakeFetcher(load("hostile.json"))).search("x", 20, deadline())
    by_id = {hit.item_id: hit for hit in hits}
    # a bad id (text, bool) is no hit; the rest stay, cleaned
    assert set(by_id) == {"920101", "920103", "920104", "920105"}
    nasty = by_id["920101"]
    assert nasty.title == "<img src=x onerror=alert(1)>"  # text: the page escapes it
    assert nasty.feed_url == ""  # javascript: is dropped
    assert nasty.thumbnail_url == ""  # data: and file: are dropped
    assert nasty.description == "Safe text"
    assert nasty.episode_count is None
    assert by_id["920105"].episode_count is None  # negative
    assert by_id["920105"].published is None  # "soon"


def test_a_payload_that_is_no_object_or_has_no_feeds_gives_nothing():
    for payload in ([], "text", None, 7, {"feeds": "no"}, {"feeds": None}, {}):
        assert adapter(FakeFetcher(payload)).search("x", 10, deadline()) == []


# --- paging ---------------------------------------------------------------------------------------------


def feeds_answer(count: int) -> dict:
    return {
        "feeds": [
            {"id": 1000 + n, "title": f"Show {n}", "url": f"https://feeds.example.org/{n}.xml"}
            for n in range(count)
        ]
    }


def test_page_two_asks_for_everything_before_it_and_keeps_the_tail():
    fetcher = FakeFetcher(feeds_answer(20))
    page = adapter(fetcher).search("x", 10, deadline(), offset=10)
    assert parse_qs(urlsplit(fetcher.calls[0][0]).query)["max"] == ["20"]
    assert [hit.item_id for hit in page] == [str(1000 + n) for n in range(10, 20)]
    assert page.more is True  # the directory answered all that was asked


def test_a_short_answer_means_there_is_no_next_page():
    page = adapter(FakeFetcher(feeds_answer(7))).search("x", 10, deadline())
    assert len(page) == 7
    assert page.more is False


def test_the_cap_is_100_and_nothing_is_asked_past_it():
    fetcher = FakeFetcher(feeds_answer(100))
    page = adapter(fetcher).search("x", 50, deadline(), offset=50)
    assert parse_qs(urlsplit(fetcher.calls[0][0]).query)["max"] == ["100"]
    assert page.more is False
    fetcher = FakeFetcher(feeds_answer(100))
    assert adapter(fetcher).search("x", 50, deadline(), offset=100) == []
    assert fetcher.calls == []


# --- the episodes ---------------------------------------------------------------------------------------


def test_the_recorded_episodes_are_listed_newest_first_and_the_bad_ones_skipped():
    found = adapter(FakeFetcher(load("episodes.json"))).episodes("920001", 0, 20, deadline())
    ids = [episode.item_id for episode in found]
    # no id, and neither guid nor file: skipped; the order of the answer is kept
    assert ids == [f"920001:{n}" for n in range(100, 92, -1)]
    first = found[0]
    assert first.title == "Episode number 100"
    assert first.guid == "guid-920001-100"
    assert first.enclosure_url == "https://media.example.org/920001/100.mp3"
    assert first.published == 1762000000 + 100 * 86400
    assert first.duration_s == 1800 + 100
    assert first.size_bytes == 10_000_100
    assert first.thumbnail_url == "https://cdn.example.org/ep/100.jpg"  # its own picture
    # without its own picture: the show's, from `feedImage`
    assert found[1].thumbnail_url == "https://cdn.example.org/art/920001.jpg"
    assert found[1].guid == ""  # the app falls back to the enclosure address
    assert found[1].enclosure_url


def test_an_episode_description_is_text_and_a_zero_duration_is_unknown():
    found = {
        e.item_id: e
        for e in adapter(FakeFetcher(load("episodes.json"))).episodes("920001", 0, 20, deadline())
    }
    assert found["920001:98"].description == "Notes with a link Plain."
    assert found["920001:97"].duration_s is None


def test_an_episode_tells_the_page_nothing_about_files_or_feeds():
    episode = adapter(FakeFetcher(load("episodes.json"))).episodes("920001", 0, 5, deadline())[0]
    data = episode.as_dict()
    assert data["kind"] == "episode"
    assert data["thumb"] is True
    assert data["item_id"] == "920001:100"
    text = json.dumps(data)
    assert "media.example.org" not in text
    assert "guid" not in text
    assert "enclosure" not in text


def test_episode_paging_asks_for_offset_plus_limit_and_keeps_the_tail():
    items = [
        {"id": n, "title": f"E{n}", "guid": f"g{n}", "enclosureUrl": f"https://m.example/{n}.mp3"}
        for n in range(1, 31)
    ]
    fetcher = FakeFetcher({"items": items})
    found = adapter(fetcher).episodes("920001", 5, 20, deadline())
    assert parse_qs(urlsplit(fetcher.calls[0][0]).query)["max"] == ["25"]
    assert [e.title for e in found] == [f"E{n}" for n in range(6, 26)]
    assert found.more is True
    short = adapter(FakeFetcher({"items": items[:8]})).episodes("920001", 0, 5, deadline())
    assert short.more is True  # 8 answered, 5 asked: more
    exact = adapter(FakeFetcher({"items": items[:3]})).episodes("920001", 0, 5, deadline())
    assert exact.more is False


def test_hostile_episodes_are_skipped_or_cleaned():
    found = adapter(FakeFetcher(load("hostile_episodes.json"))).episodes(
        "920001", 0, 20, deadline()
    )
    assert [e.item_id for e in found] == ["920001:1"]
    only = found[0]
    assert only.title == "<b>bold</b>"  # text, escaped by the page
    assert len(only.guid) == 500  # cut
    assert only.description == "text"
    assert only.duration_s is None
    assert only.size_bytes is None
    assert only.published is None


@pytest.mark.parametrize("bad", ["", "abc", "../1", "1:2", "1 2", "9" * 13, "1;2"])
def test_an_episode_list_for_a_malformed_id_is_refused_before_any_request(bad):
    fetcher = FakeFetcher({"items": []})
    with pytest.raises(InvalidItemId):
        adapter(fetcher).episodes(bad, 0, 5, deadline())
    assert fetcher.calls == []


def test_a_podcast_cannot_be_resolved_to_a_download_plan():
    with pytest.raises(InvalidItemId, match="episode by episode"):
        adapter(FakeFetcher({})).resolve("920001", deadline())


# --- the key ----------------------------------------------------------------------------------------------


def test_without_a_key_nothing_is_asked_and_the_error_names_no_secret():
    fetcher = FakeFetcher({"feeds": []})
    with pytest.raises(SourceError, match="API key is missing"):
        adapter(fetcher, key="", secret="").search("x", 10, deadline())
    assert fetcher.calls == []


@pytest.mark.parametrize(
    "message", ["api.podcastindex.org answered HTTP 401", "x answered HTTP 403"]
)
def test_a_refused_key_becomes_a_readable_warning_without_the_status_text_of_the_api(message):
    fetcher = FakeFetcher(error=FetchError("bad_response", message))
    with pytest.raises(SourceError) as error:
        adapter(fetcher).search("x", 10, deadline())
    assert str(error.value) == "the Podcast Index refused the API key"


def test_other_failures_pass_on_as_the_sources_own_safe_message():
    fetcher = FakeFetcher(
        error=FetchError("temporary", "api.podcastindex.org answered HTTP 503; try later")
    )
    with pytest.raises(SourceError, match="503"):
        adapter(fetcher).search("x", 10, deadline())


@pytest.mark.security
def test_the_key_and_the_secret_are_in_no_log_no_error_no_repr(caplog):
    fetcher = FakeFetcher(error=FetchError("temporary", "api.podcastindex.org answered HTTP 503"))
    built = adapter(fetcher)
    with caplog.at_level("DEBUG"), pytest.raises(SourceError) as error:
        built.search("x", 10, deadline())
    everything = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    everything += str(error.value) + repr(built) + repr(error.value)
    headers = pi.auth_headers(KEY, SECRET, NOW)
    for secret in (KEY, SECRET, headers["Authorization"]):
        assert secret not in everything


def test_the_adapter_never_adds_credentials_to_any_other_host():
    """The headers are always bound to the API host; a call names no other."""
    fetcher = FakeFetcher({"feeds": [], "items": []})
    built = adapter(fetcher)
    built.search("x", 10, deadline())
    built.episodes("5", 0, 5, deadline())
    for _url, kwargs in fetcher.calls:
        assert kwargs["extra_headers_host"] == "api.podcastindex.org"
        assert _url.startswith("https://api.podcastindex.org/")
