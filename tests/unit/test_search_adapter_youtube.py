"""The YouTube search adapter (#94): fixture contract, invalid ids, default off, hostile fields,
resolve and the pinned extractor allow-list. No test uses the network: the extractor is injected
or yt-dlp's downloader class is replaced by a fake."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ytp import __version__, search
from ytp.metadata import sanitize_name
from ytp.search import AdapterContext
from ytp.search.adapters import youtube as yt_adapter
from ytp.search.adapters.youtube import (
    ALLOWED_EXTRACTORS,
    SPEC,
    YoutubeSearch,
    search_with_ytdlp,
)
from ytp.search.base import DownloadPlan, InvalidItemId, SourceError
from ytp.search.service import SearchService
from ytp.youtube import VIDEO_ID, ProbeError

FIXTURES = Path(__file__).resolve().parents[2] / "tests/fixtures/search/youtube"
EXPECTED_FLAT_IDS = ["-l8dz9v7J3M", "aqz-KE-bpKQ", "12345678901", "0123456789-", "valid_ID-12"]


def deadline(seconds: float = 15.0) -> float:
    return time.monotonic() + seconds


def load(name: str) -> list[dict[str, Any]]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class Extractor:
    """The injected yt-dlp extraction callable: records its calls, answers with `entries`."""

    def __init__(self, entries: list[Any] | None = None, error: Exception | None = None):
        self.entries = entries or []
        self.error = error
        self.calls: list[tuple[str, dict[str, Any], int]] = []

    def __call__(self, url: str, options: dict[str, Any], limit: int) -> list[Any]:
        self.calls.append((url, options, limit))
        if self.error is not None:
            raise self.error
        return self.entries


def adapter(
    entries: list[Any] | None = None,
    *,
    error: Exception | None = None,
    extract: Extractor | None = None,
    **kwargs: Any,
) -> tuple[YoutubeSearch, Extractor]:
    extract = extract or Extractor(entries, error)
    return YoutubeSearch(extract=extract, **kwargs), extract


# --- the source's paperwork and the pinned extractor names -------------------------------


def test_allowed_extractor_names_are_the_ones_of_the_pinned_yt_dlp():
    from yt_dlp.extractor import gen_extractor_classes

    names = {ie.IE_NAME for ie in gen_extractor_classes()}
    # Exact names in yt-dlp==2026.10.26; allowed_extractors fullmatches them.
    assert set(ALLOWED_EXTRACTORS) == {"youtube", "youtube:search"}
    assert set(ALLOWED_EXTRACTORS) <= names


def test_the_spec_is_youtube_only_and_minimal():
    assert SPEC.name == "youtube"
    assert SPEC.kinds == ("youtube",)
    assert SPEC.default_target == "video"
    assert SPEC.allowed_hosts == ("youtube.com", "youtu.be")
    assert SPEC.rate_limit_per_second == 1.0
    assert SPEC.enabled_by_default is False
    assert "youtube-premium" in SPEC.user_agent
    assert __version__ in SPEC.user_agent
    assert SPEC.allows_host("www.youtube.com")
    assert SPEC.allows_host("youtu.be")
    assert not SPEC.allows_host("youtube.com.evil.example")


def test_the_adapter_is_registered_and_off_by_default_in_the_service():
    entry = search.find("youtube")
    assert entry is not None
    assert entry.spec is SPEC
    settings = SimpleNamespace(search_sources=(), ytdlp_proxy="")
    service = SearchService(
        (entry,), settings, lambda: None, AdapterContext(settings=settings, fetcher=None)
    )
    assert service.enabled("youtube") is False
    assert service.enabled_names() == []
    (view,) = service.sources_view()
    assert view["name"] == "youtube"
    assert view["enabled"] is False
    # SEARCH_SOURCES is the way to switch it on at start.
    on = SearchService(
        (entry,),
        SimpleNamespace(search_sources=("youtube",), ytdlp_proxy=""),
        lambda: None,
        AdapterContext(settings=SimpleNamespace(ytdlp_proxy=""), fetcher=None),
    )
    assert on.enabled("youtube") is True


# --- the fixture contract and the options ------------------------------------------------


def test_the_flat_fixture_has_valid_and_invalid_entries_and_a_missing_title():
    entries = [entry for entry in load("search_flat.json") if isinstance(entry, dict)]
    ids = [entry.get("id") for entry in entries]
    assert any(isinstance(value, str) and VIDEO_ID.fullmatch(value) for value in ids)
    assert any(not (isinstance(value, str) and VIDEO_ID.fullmatch(value)) for value in ids)
    assert any(entry.get("title") is None for entry in entries)
    assert any(entry.get("duration") is None for entry in entries)


def test_search_keeps_only_valid_video_ids_and_builds_the_hit():
    found, extract = adapter(load("search_flat.json"))
    results = found.search("big buck bunny", 25, deadline())

    assert [result.item_id for result in results] == EXPECTED_FLAT_IDS
    assert all(result.source == "youtube" for result in results)
    assert all(result.kind == "youtube" for result in results)
    assert all(result.suggested_target == "video" for result in results)
    assert all(
        result.page_url == f"https://www.youtube.com/watch?v={result.item_id}" for result in results
    )

    first = results[0]
    assert first.title == "Big Buck Bunny"
    assert first.duration_s == 596
    assert first.suggested_metadata == {"channel": "Blender", "title": "Big Buck Bunny"}

    # A missing title becomes the id; the metadata leaves the title out (it is not "present").
    missing = results[3]
    assert (missing.item_id, missing.title) == ("0123456789-", "0123456789-")
    assert missing.suggested_metadata == {"channel": "No title here"}

    # A duration of the wrong type and a missing channel are simply absent.
    wrong = results[4]
    assert wrong.item_id == "valid_ID-12"
    assert wrong.duration_s is None
    assert wrong.suggested_metadata == {"title": "no channel and a duration of the wrong type"}

    # One call, the ytsearch25 address, and the limit is cut off at 25.
    assert extract.calls[0][0] == "ytsearch25:big buck bunny"
    assert extract.calls[0][2] == 25


def test_the_uploader_is_the_channel_when_the_flat_entry_has_no_channel():
    """#139: YouTube's flat entry names the channel as `channel` or, when that is missing,
    `uploader`; the hit carries it as plain text for the meta line."""
    found, _ = adapter([{"id": "aqz-KE-bpKQ", "title": "A video", "uploader": "Uploader & Co"}])
    (hit,) = found.search("anything", 25, deadline())
    assert hit.suggested_metadata["channel"] == "Uploader & Co"


def test_the_options_are_the_channel_lister_ones_plus_the_search_extractor():
    found, extract = adapter(load("search_flat.json"), proxy="http://gluetun:8888")
    found.search("bunny", 25, deadline(60.0))  # long enough that the socket timeout is the cap

    _, options, limit = extract.calls[0]
    assert limit == 25
    assert options["extract_flat"] == "in_playlist"
    assert options["noplaylist"] is False
    assert options["allowed_extractors"] == ["youtube", "youtube:search"]
    assert options["useragent"] == SPEC.user_agent, "the source's honest UA reaches yt-dlp"
    assert options["proxy"] == "http://gluetun:8888"
    assert options["socket_timeout"] == pytest.approx(yt_adapter.SOCKET_TIMEOUT)
    assert options["skip_download"] is True
    assert options["cachedir"] is False


def test_a_non_finite_duration_is_dropped_instead_of_raising():
    results = YoutubeSearch._to_results(
        [{"id": "aqz-KE-bpKQ", "title": "x", "duration": float("inf")}], 1
    )
    assert results[0].duration_s is None


def test_without_a_proxy_no_proxy_option_is_passed():
    found, extract = adapter(load("search_flat.json"))
    found.search("bunny", 25, deadline())
    assert "proxy" not in extract.calls[0][1]


def test_the_proxy_comes_from_the_settings():
    settings = SimpleNamespace(ytdlp_proxy="http://gluetun:8888")
    found, extract = adapter(
        load("search_flat.json"),
        context=AdapterContext(settings=settings, fetcher=None),
    )
    found.search("bunny", 25, deadline())
    assert extract.calls[0][1]["proxy"] == "http://gluetun:8888"


def test_the_limit_caps_the_hits_and_the_extractor_call():
    found, extract = adapter(load("search_flat.json"))
    assert len(found.search("bunny", 2, deadline())) == 2
    assert extract.calls[0][2] == 2
    assert found.search("bunny", 0, deadline()) == []
    assert len(extract.calls) == 1, "a limit of zero asks nobody"


def test_search_with_ytdlp_asks_for_a_flat_list_without_processing(monkeypatch):
    import yt_dlp

    seen: dict[str, Any] = {}

    class FakeYDL:
        def __init__(self, options):
            seen["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def extract_info(self, url, *, download, process):
            seen.update(url=url, download=download, process=process)
            return {"entries": [{"id": "aqz-KE-bpKQ"}, "not a dict"]}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    entries = search_with_ytdlp("ytsearch25:bunny", {"quiet": True}, 25)
    assert entries == [{"id": "aqz-KE-bpKQ"}]
    assert seen["url"] == "ytsearch25:bunny"
    assert seen["download"] is False
    assert seen["process"] is False


# --- failures become warnings, the query never reaches a log -----------------------------


def test_a_bot_check_becomes_a_source_error_with_the_existing_message(monkeypatch):
    import yt_dlp

    class BotCheckYDL:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def extract_info(self, url, *, download, process):
            raise yt_dlp.utils.DownloadError("Sign in to confirm you're not a bot")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", BotCheckYDL)
    with pytest.raises(SourceError, match="not a bot"):
        YoutubeSearch(proxy="").search("bunny", 25, deadline())


def test_a_crashing_extractor_is_a_warning_and_never_logs_the_query(monkeypatch, caplog):
    import yt_dlp

    secret = "Verschlusssache Nordlicht 1987"

    class CrashingYDL:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def extract_info(self, url, *, download, process):
            raise RuntimeError(f"boom for {url}")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", CrashingYDL)
    with (
        caplog.at_level(logging.ERROR, logger="ytp.search.adapters.youtube"),
        pytest.raises(SourceError, match="failed unexpectedly") as error,
    ):
        YoutubeSearch(proxy="").search(secret, 25, deadline())
    assert secret not in str(error.value)
    assert secret not in caplog.text


def test_an_injected_probe_error_becomes_a_source_error():
    found, _ = adapter(error=ProbeError("bot_check", "YouTube wants proof that this is not a bot"))
    with pytest.raises(SourceError, match="not a bot"):
        found.search("bunny", 25, deadline())


def test_a_passed_deadline_asks_nobody():
    found, extract = adapter([])
    with pytest.raises(SourceError, match="did not answer in time"):
        found.search("bunny", 25, time.monotonic() - 1)
    assert extract.calls == []


# --- the hostile fixture ------------------------------------------------------------------


def test_the_hostile_fixture_is_harmless_and_only_valid_ids_survive():
    found, _ = adapter(load("search_hostile.json"))
    results = found.search("anything", 25, deadline())
    by_id = {result.item_id: result for result in results}

    assert set(by_id) == {
        "evilTitle01",
        "hugeTitle01",
        "controlCh01",
        "noTitle0001",
        "validId0001",
        "dupeTitle01",
    }
    assert all(
        result.page_url == f"https://www.youtube.com/watch?v={result.item_id}" for result in results
    ), "the extractor's own (hostile) URL is never used"

    # Markup stays display text; the page escapes it with textContent.
    evil = by_id["evilTitle01"]
    assert "<script>" in evil.title
    assert "</script>" in evil.title
    assert "<img" in evil.suggested_metadata["channel"]
    assert evil.page_url == "https://www.youtube.com/watch?v=evilTitle01"

    huge = by_id["hugeTitle01"]
    assert huge.title == "H" * 300, "a huge title is cut to 300 characters"
    assert huge.suggested_metadata["channel"] == sanitize_name("C" * 300, "YouTube")
    assert huge.duration_s == 999999999999

    control = by_id["controlCh01"]
    assert all(char.isprintable() or char == " " for char in control.title)
    assert all(char.isprintable() or char == " " for char in control.suggested_metadata["channel"])

    missing = by_id["noTitle0001"]
    assert missing.title == "noTitle0001"
    assert "title" not in missing.suggested_metadata

    negative = by_id["validId0001"]
    assert negative.duration_s is None
    assert "channel" not in negative.suggested_metadata


# --- resolve ------------------------------------------------------------------------------


def test_resolve_validates_the_video_id_and_returns_a_plan():
    found, extract = adapter([])
    plan = found.resolve("aqz-KE-bpKQ", time.monotonic())
    assert plan == DownloadPlan(
        kind="youtube",
        url="https://www.youtube.com/watch?v=aqz-KE-bpKQ",
        title="aqz-KE-bpKQ",
        extension_hint="mp4",
    )
    assert extract.calls == [], "resolve needs no network"


@pytest.mark.parametrize("bad", ["abc", "ABCDEFGHIJKL", "", "../x", "a b", None, 42, "aqz-KE-bpK"])
def test_resolve_refuses_an_item_id_that_is_not_a_video_id(bad):
    found, extract = adapter([])
    with pytest.raises(InvalidItemId, match=r"item id|video id"):
        found.resolve(bad, time.monotonic())
    assert extract.calls == []


def test_resolve_uses_the_title_known_from_the_last_search():
    found, _ = adapter(load("search_flat.json"))
    found.search("bunny", 25, deadline())
    plan = found.resolve("-l8dz9v7J3M", time.monotonic())
    assert plan.title == "Big Buck Bunny"
    assert plan.url == "https://www.youtube.com/watch?v=-l8dz9v7J3M"


# --- paging (#102) ---------------------------------------------------------------------------


def test_a_first_page_of_fifty_asks_for_ytsearch50_and_may_have_more():
    entries = [{"id": f"video{number:06d}", "title": f"Video {number}"} for number in range(50)]
    found, extract = adapter(entries)
    results = found.search("bunny", 50, deadline())
    assert extract.calls[0][0] == "ytsearch50:bunny"
    assert extract.calls[0][2] == 50
    assert len(results) == 50
    assert results.more is True


def test_the_second_page_asks_for_a_hundred_and_keeps_the_tail():
    entries = [{"id": f"video{number:06d}", "title": f"Video {number}"} for number in range(100)]
    found, extract = adapter(entries)
    results = found.search("bunny", 50, deadline(), offset=50)
    assert extract.calls[0][0] == "ytsearch100:bunny"
    assert [result.title for result in results][:2] == ["Video 50", "Video 51"]
    assert len(results) == 50
    assert results.more is True, "yt-dlp had a full list; the service applies the cap of 100"


def test_a_short_list_is_the_end_and_a_page_past_the_cap_asks_nobody():
    entries = [{"id": f"video{number:06d}", "title": f"Video {number}"} for number in range(70)]
    found, extract = adapter(entries)
    results = found.search("bunny", 50, deadline(), offset=50)
    assert len(results) == 20
    assert results.more is False
    past = found.search("bunny", 50, deadline(), offset=100)
    assert (past, past.more) == ([], False)
    assert len(extract.calls) == 1


def test_the_spec_caps_the_source_at_one_hundred_hits():
    assert SPEC.max_hits == 100


# --- the total of the whole query (#104) -------------------------------------------------------


def test_yt_dlp_does_not_count_the_hits_so_there_is_no_total():
    entries = [{"id": f"video{number:06d}", "title": f"Video {number}"} for number in range(50)]
    found, _extract = adapter(entries)
    assert found.search("bunny", 50, deadline()).total is None
