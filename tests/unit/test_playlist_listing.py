"""Listing a playlist (issue #156): the restricted yt-dlp it is asked with, the playlist's order,
the Shorts that are always left out, the placeholders of deleted and private videos, odd values, the
errors (private, gone, bot check: reported, never worked around) and the paging with the cache of
the playlist popup. Fake yt-dlp; nothing touches the network."""

from __future__ import annotations

import threading

import pytest

from ytp.channel_tiles import FIRST_RAW, PAGE_SIZE, ChannelTiles, PlaylistTileLister
from ytp.channel_videos import (
    PLAYLIST_EXTRACTORS,
    ChannelLister,
    TileEntry,
    _list_playlist_with_ytdlp,
)
from ytp.youtube import ProbeError, YoutubeProbe

PLAYLIST = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
OTHER = "PLbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def vid(number: int) -> str:
    return f"v{number:010d}"[-11:].replace("v", "A")


def entry(number: int, **extra) -> dict:
    return {
        "id": vid(number),
        "title": f"Track {number}",
        "channel": f"Artist {number % 3} - Topic",
        "duration": 200,
        "view_count": 1000 + number,
        "url": f"https://www.youtube.com/watch?v={vid(number)}",
        **extra,
    }


class FakeYtdlp:
    """`ChannelLister(extract_playlist=...)`: records what it was asked, answers a playlist."""

    def __init__(self, entries=None, head=None, error=None):
        self.entries = entries if entries is not None else []
        self.head = head if head is not None else {"title": "Mix of 2026", "channel": "DJ Owner"}
        self.error = error
        self.calls: list[tuple[str, dict, int]] = []

    def __call__(self, url, options, limit):
        self.calls.append((url, options, limit))
        if self.error is not None:
            raise self.error
        return self.head, self.entries[:limit]


def lister(extract_playlist) -> ChannelLister:
    return ChannelLister(YoutubeProbe(), extract_playlist=extract_playlist)


# --- what yt-dlp is asked ---------------------------------------------------------------------


def test_the_listing_asks_a_rebuilt_address_with_the_restricted_yt_dlp():
    fake = FakeYtdlp([entry(1)])
    lister(fake).list_playlist(PLAYLIST, 50)
    ((url, options, limit),) = fake.calls
    assert url == f"https://www.youtube.com/playlist?list={PLAYLIST}"
    assert limit == 50
    assert options["extract_flat"] == "in_playlist"
    assert options["allowed_extractors"] == list(PLAYLIST_EXTRACTORS) == ["youtube", "youtube:tab"]
    assert options["extractor_args"] == {"youtubetab": {"approximate_date": [""]}}
    assert options["skip_download"] is True
    assert options["cachedir"] is False
    assert options["enable_file_urls"] is False
    assert "cookiefile" not in options, "no login: only an admin's own cookie file is ever used"


@pytest.mark.parametrize(
    "value",
    ["", "x", "RDdQw4w9WgXcQ", "WL", "../../etc/passwd", PLAYLIST + "&x=1", PLAYLIST + "\n", "PL"],
)
def test_an_id_that_is_not_a_playlist_id_never_reaches_yt_dlp(value):
    fake = FakeYtdlp([entry(1)])
    with pytest.raises(ProbeError) as error:
        lister(fake).list_playlist(value, 50)
    assert error.value.kind == "unsupported"
    assert fake.calls == []


def test_the_extractor_names_are_exactly_youtube():
    assert PLAYLIST_EXTRACTORS == ("youtube", "youtube:tab")


# --- the entries ------------------------------------------------------------------------------


def test_the_playlist_keeps_its_own_order_and_names_its_title_and_owner():
    raw = [entry(5), entry(2), entry(9), entry(1)]
    listing = lister(FakeYtdlp(raw)).list_playlist(PLAYLIST, 50)
    assert [e.video_id for e in listing.entries] == [vid(5), vid(2), vid(9), vid(1)]
    assert (listing.title, listing.owner) == ("Mix of 2026", "DJ Owner")
    assert listing.raw == 4
    assert listing.complete is True


def test_every_entry_has_its_own_channel_not_the_playlists():
    listing = lister(FakeYtdlp([entry(1), entry(2, channel=None, uploader="Solo")]))
    a, b = listing.list_playlist(PLAYLIST, 50).entries
    assert a.channel == "Artist 1 - Topic"
    assert b.channel == "Solo"


def test_deleted_private_and_duplicate_entries_and_odd_values_are_left_out():
    raw = [
        entry(1),
        entry(2, title="[Private video]"),
        entry(3, title="[Deleted video]"),
        entry(4, availability="private"),
        entry(5, availability="needs_auth"),
        entry(1),  # a duplicate
        {"id": "short", "title": "bad id"},
        {"title": "no id"},
        "not a dict",
        entry(6, view_count=True, timestamp=True, duration="long"),
        entry(7, view_count=-5, timestamp=-1),
        entry(8),
    ]
    listing = lister(FakeYtdlp(raw)).list_playlist(PLAYLIST, 50)
    assert [e.video_id for e in listing.entries] == [vid(1), vid(6), vid(7), vid(8)]
    odd = listing.entries[1]
    assert (odd.views, odd.timestamp, odd.duration) == (None, None, 0)
    assert listing.entries[2].views is None
    assert listing.entries[2].timestamp is None
    assert listing.raw == 12


def test_the_listing_is_complete_when_yt_dlp_gave_fewer_than_asked():
    tool = lister(FakeYtdlp([entry(n) for n in range(1, 11)]))
    assert tool.list_playlist(PLAYLIST, 48).complete is True
    assert tool.list_playlist(PLAYLIST, 10).complete is False


# --- the tiles: Shorts never, the playlist's order -----------------------------------------------


def test_shorts_running_streams_and_premieres_are_left_out_and_finished_streams_stay():
    raw = [
        entry(1),
        entry(2, url="https://www.youtube.com/shorts/abcdefghijk"),
        entry(3, live_status="is_live", duration=None),
        entry(4, live_status="was_live", duration=7200),
        entry(5, live_status="is_upcoming", duration=None),
        entry(6, media_type="short"),
        entry(7),
    ]
    listing = lister(FakeYtdlp(raw)).list_playlist_tiles(PLAYLIST, 50)
    assert [t.video_id for t in listing.tiles] == [vid(1), vid(4), vid(7)]
    assert [t.finished_stream for t in listing.tiles] == [False, True, False]
    assert listing.raw == 7
    assert (listing.title, listing.owner) == ("Mix of 2026", "DJ Owner")


def test_a_short_clip_that_is_a_normal_landscape_video_stays():
    raw = [entry(1, duration=45), entry(2, duration=59, media_type="video")]
    tiles = lister(FakeYtdlp(raw)).list_playlist_tiles(PLAYLIST, 50).tiles
    assert [t.video_id for t in tiles] == [vid(1), vid(2)]


def test_a_tile_has_title_channel_duration_and_views():
    (tile,) = lister(FakeYtdlp([entry(1)])).list_playlist_tiles(PLAYLIST, 10).tiles
    assert tile == TileEntry(vid(1), "Track 1", 200, 1001, None, False, "Artist 1 - Topic")


# --- the errors --------------------------------------------------------------------------------


def test_a_bot_check_is_not_swallowed():
    fake = FakeYtdlp(error=ProbeError("bot_check", "Sign in to confirm you're not a bot"))
    with pytest.raises(ProbeError) as error:
        lister(fake).list_playlist(PLAYLIST, 24)
    assert error.value.kind == "bot_check"


def test_an_odd_failure_of_yt_dlp_becomes_a_probe_error_not_a_500():
    with pytest.raises(ProbeError) as error:
        lister(FakeYtdlp(error=RuntimeError("boom"))).list_playlist(PLAYLIST, 24)
    assert error.value.kind == "unknown"


class FakeYoutubeDL:
    """Stands in for yt_dlp.YoutubeDL: a lazy playlist of 1000 videos, or an error."""

    pulled = 0
    error: Exception | None = None
    info: dict | None = None

    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download, process):
        assert (download, process) == (False, False)
        if self.error is not None:
            raise self.error

        def pages():
            for number in range(1000):
                FakeYoutubeDL.pulled += 1
                yield {"id": f"{number:011d}", "title": str(number)}

        return self.info or {
            "_type": "playlist",
            "title": "Big",
            "uploader": "Me",
            "entries": pages(),
        }


@pytest.fixture
def fake_ytdlp(monkeypatch):
    import yt_dlp

    FakeYoutubeDL.pulled = 0
    FakeYoutubeDL.error = None
    FakeYoutubeDL.info = None
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
    return FakeYoutubeDL


@pytest.mark.real_ytdlp
def test_only_the_asked_number_of_entries_is_pulled_and_the_head_is_returned(fake_ytdlp):
    head, entries = _list_playlist_with_ytdlp("https://www.youtube.com/playlist?list=x", {}, 30)
    assert len(entries) == 30
    assert fake_ytdlp.pulled <= 31, "the rest of the playlist was not walked through"
    assert head["title"] == "Big"
    assert "entries" not in head


@pytest.mark.real_ytdlp
def test_a_reply_without_entries_is_an_error(fake_ytdlp):
    fake_ytdlp.info = {"_type": "video", "title": "x"}
    with pytest.raises(ProbeError) as error:
        _list_playlist_with_ytdlp("https://www.youtube.com/playlist?list=x", {}, 30)
    assert error.value.kind == "unknown"


@pytest.mark.real_ytdlp
@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("ERROR: [youtube:tab] PLx: This playlist is private", "private"),
        ("ERROR: [youtube:tab] PLx: Sign in to view this playlist", "private"),
        ("ERROR: [youtube:tab] PLx: The playlist does not exist.", "not_found"),
        ("ERROR: [youtube:tab] RDx: This playlist type is unviewable.", "unsupported"),
        ("ERROR: Unable to download API page: HTTP Error 404: Not Found", "not_found"),
        ("Sign in to confirm you're not a bot", "bot_check"),
        ("<urlopen error [Errno 111] Connection refused>", "network"),
        ("something nobody expected", "unknown"),
    ],
)
def test_yt_dlp_failures_are_sorted_into_kinds(fake_ytdlp, message, kind):
    import yt_dlp

    fake_ytdlp.error = yt_dlp.utils.DownloadError(message)
    with pytest.raises(ProbeError) as error:
        _list_playlist_with_ytdlp("https://www.youtube.com/playlist?list=x", {}, 30)
    assert error.value.kind == kind
    assert error.value.message


# --- paging and the cache of the popup ---------------------------------------------------------


class CountingLister:
    """Stands in for the ChannelLister: `total` videos in a playlist, every call counted."""

    def __init__(self, total=200, delay=0.0, title="Mix of 2026", owner="DJ Owner"):
        self.total = total
        self.delay = delay
        self.title = title
        self.owner = owner
        self.calls: list[tuple[str, int]] = []
        self.lock = threading.Lock()

    def list_playlist_tiles(self, playlist_id, limit):
        from ytp.channel_videos import TileListing

        with self.lock:
            self.calls.append((playlist_id, limit))
        if self.delay:
            import time

            time.sleep(self.delay)
        count = min(self.total, limit)
        tiles = [
            TileEntry(vid(n), f"Track {n}", 60, n, None, False, "Ch") for n in range(1, count + 1)
        ]
        return TileListing(tiles, count, self.total <= limit, True, self.title, self.owner)


def pages(total=200, **kwargs):
    fake = CountingLister(total, **kwargs)
    return fake, ChannelTiles(PlaylistTileLister(fake))


def test_pages_come_in_the_playlists_order_and_scrolling_does_not_list_again():
    fake, tiles = pages()
    first = tiles.page(PLAYLIST, "videos", 0, PAGE_SIZE)
    assert [t.video_id for t in first.tiles] == [vid(n) for n in range(1, 25)]
    assert first.more is True
    second = tiles.page(PLAYLIST, "videos", 24, PAGE_SIZE)
    assert second.tiles[0].video_id == vid(25)
    assert len(fake.calls) == 1, "the second page came from the cache"
    assert fake.calls[0][1] >= FIRST_RAW


def test_the_title_and_owner_come_with_every_page_even_from_the_cache():
    _, tiles = pages()
    for offset in (0, 24):
        page = tiles.page(PLAYLIST, "videos", offset, PAGE_SIZE)
        assert (page.title, page.owner) == ("Mix of 2026", "DJ Owner")


def test_the_last_page_says_there_is_no_more():
    _, tiles = pages(total=30)
    last = tiles.page(PLAYLIST, "videos", 24, PAGE_SIZE)
    assert len(last.tiles) == 6
    assert last.more is False
    assert tiles.page(PLAYLIST, "videos", 48, PAGE_SIZE).tiles == []


def test_one_listing_at_a_time_per_playlist_and_two_playlists_independently():
    fake, tiles = pages(delay=0.2)
    results = []

    def ask():
        results.append(tiles.page(PLAYLIST, "videos", 0, PAGE_SIZE))

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 4
    assert len(fake.calls) == 1, "the others waited for the first listing and used its cache"
    tiles.page(OTHER, "videos", 0, PAGE_SIZE)
    assert [call[0] for call in fake.calls] == [PLAYLIST, OTHER]


def test_a_failed_listing_is_not_cached():
    class Failing(CountingLister):
        def list_playlist_tiles(self, playlist_id, limit):
            self.calls.append((playlist_id, limit))
            raise ProbeError("bot_check", "Sign in")

    fake = Failing()
    tiles = ChannelTiles(PlaylistTileLister(fake))
    for _ in range(2):
        with pytest.raises(ProbeError):
            tiles.page(PLAYLIST, "videos", 0, PAGE_SIZE)
    assert len(fake.calls) == 2
