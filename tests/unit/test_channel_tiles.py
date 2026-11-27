"""The tiles of a channel popup (issue #150): the listing and its rules (Shorts never, finished
live streams yes, running and upcoming no), the cache and the paging, and the route: the channel is
named by a subscription or a hit and never by an id of the browser, the "already downloaded" marks,
and the pictures that only ever go through the thumbnail service. Fake yt-dlp; nothing touches
the network."""

from __future__ import annotations

import threading
import time

import pytest

from tests.helpers.accounts_app import add_account, client_for
from tests.helpers.accounts_app import running as auth_running
from tests.helpers.app import stop_download_workers
from tests.helpers.clock import Clock
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, spec_for
from ytp import accounts, jobs, subscriptions
from ytp.channel_tiles import FIRST_RAW, MAX_TILES, PAGE_SIZE, ChannelTiles
from ytp.channel_videos import ChannelLister, TileEntry, TileListing
from ytp.channels import Channel
from ytp.search.service import HitRef, SearchService
from ytp.video_filter import VideoTraits, tile_skip_reason
from ytp.youtube import ProbeError

pytestmark = pytest.mark.real_auth  # the routes' own sign-in, not the tests' stand-in admin

CHANNEL = "UC" + "a" * 22
OTHER_CHANNEL = "UC" + "b" * 22


def vid(number: int) -> str:
    return f"v{number:010d}"[-11:].replace("v", "A")


def entry(number: int, **extra) -> dict:
    return {
        "id": vid(number),
        "title": f"Video {number}",
        "duration": 300,
        "view_count": 1000 + number,
        "timestamp": 1790000000 - number * 86400,
        "url": f"https://www.youtube.com/watch?v={vid(number)}",
        **extra,
    }


# --- the rules ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({"duration": 600, "webpage_url": "https://www.youtube.com/watch?v=x"}, None),
        ({"live_status": "was_live", "duration": 3600}, None),  # a finished stream is shown
        ({"was_live": True, "duration": 3600}, None),
        ({"live_status": "is_live"}, "live"),
        ({"is_live": True}, "live"),
        ({"live_status": "post_live"}, "live"),  # ended but still being processed
        ({"media_type": "livestream"}, "live"),
        ({"live_status": "is_upcoming"}, "premiere"),
        ({"media_type": "short"}, "short"),
        ({"webpage_url": "https://www.youtube.com/shorts/abcdefghijk"}, "short"),
        ({"duration": 45, "width": 1080, "height": 1920}, "short"),
        (
            {"duration": 45, "width": 1920, "height": 1080},
            None,
        ),  # a short landscape clip is a video
        ({"duration": 45}, None),  # unknown size: an ordinary video is never dropped on a guess
    ],
)
def test_the_tile_rules(info, expected):
    assert tile_skip_reason(VideoTraits.from_info(info)) == expected


def test_the_pollers_rules_still_skip_every_stream():
    from ytp.video_filter import skip_reason

    assert skip_reason(VideoTraits.from_info({"live_status": "was_live"})) == "live"


# --- the listing ------------------------------------------------------------------------------


class FakeYtdlp:
    """`ChannelLister(extract=...)`: records what it was asked and answers per tab."""

    def __init__(self, videos=None, streams=None, error=None, no_streams=False):
        self.videos = videos or []
        self.streams = streams or []
        self.error = error
        self.no_streams = no_streams
        self.calls: list[tuple[str, dict, int]] = []

    def __call__(self, url, options, limit):
        self.calls.append((url, options, limit))
        if self.error is not None:
            raise self.error
        if url.endswith("/streams"):
            if self.no_streams:
                raise ProbeError("no_tab", "This channel has no such tab.")
            return self.streams[:limit]
        return self.videos[:limit]


def lister(extract) -> ChannelLister:
    from ytp.youtube import YoutubeProbe

    return ChannelLister(YoutubeProbe(), extract=extract)


def test_the_listing_asks_a_channel_tab_with_approximate_dates():
    fake = FakeYtdlp(videos=[entry(1)], streams=[entry(2, live_status="was_live")])
    tool = lister(fake)
    tool.list_tiles(CHANNEL, "videos", 24)
    tool.list_tiles(CHANNEL, "streams", 24)
    urls = [call[0] for call in fake.calls]
    assert urls == [
        f"https://www.youtube.com/channel/{CHANNEL}/videos",
        f"https://www.youtube.com/channel/{CHANNEL}/streams",
    ]
    for _url, options, _limit in fake.calls:
        assert options["extractor_args"] == {"youtubetab": {"approximate_date": [""]}}
        assert options["extract_flat"] == "in_playlist"
        assert options["allowed_extractors"] == ["youtube", "youtube:tab"]


def test_a_tab_that_is_not_videos_or_streams_is_never_asked():
    fake = FakeYtdlp()
    with pytest.raises(ProbeError) as error:
        lister(fake)._flat(CHANNEL, 10, "shorts")
    assert error.value.kind == "unsupported"
    assert fake.calls == []


def test_the_poller_and_the_back_catalogue_ask_as_before():
    fake = FakeYtdlp(videos=[entry(1)])
    tool = lister(fake)
    tool.list(CHANNEL)
    tool.list_catalogue(CHANNEL)
    for url, options, _limit in fake.calls:
        assert url == f"https://www.youtube.com/channel/{CHANNEL}/videos"
        assert "extractor_args" not in options


def test_shorts_and_running_streams_are_left_out_and_finished_streams_stay():
    raw = [
        entry(1),
        entry(2, url="https://www.youtube.com/shorts/abcdefghijk"),
        entry(3, live_status="is_live", duration=None),
        entry(4, live_status="was_live", duration=7200),
        entry(5, live_status="is_upcoming", duration=None),
        entry(6, media_type="short"),
        entry(7),
    ]
    listing = lister(FakeYtdlp(streams=raw)).list_tiles(CHANNEL, "streams", 50)
    assert [t.video_id for t in listing.tiles] == [vid(1), vid(4), vid(7)]
    assert [t.finished_stream for t in listing.tiles] == [False, True, False]
    assert listing.raw == 7
    assert listing.complete is True


def test_a_tile_has_title_duration_views_and_an_approximate_date():
    (tile,) = lister(FakeYtdlp(videos=[entry(1)])).list_tiles(CHANNEL, "videos", 10).tiles
    assert tile == TileEntry(vid(1), "Video 1", 300, 1001, 1790000000 - 86400, False)


def test_odd_values_of_the_listing_never_break_a_tile():
    raw = [
        entry(1, view_count=True, timestamp=True, duration="long"),
        entry(2, view_count=-5, timestamp=-1),
        entry(3, view_count="many", timestamp="soon"),
        {"id": "short", "title": "bad id"},
        {"id": vid(4)},
        {"title": "no id"},
        entry(1),  # a duplicate
        "not a dict",
    ]
    tiles = lister(FakeYtdlp(videos=raw)).list_tiles(CHANNEL, "videos", 50).tiles
    assert [t.video_id for t in tiles] == [vid(1), vid(2), vid(3), vid(4)]
    first = tiles[0]
    assert (first.views, first.timestamp, first.duration) == (None, None, 0)
    assert tiles[1].views is None
    assert tiles[1].timestamp is None
    assert tiles[3].title == ""


def test_a_channel_without_a_streams_tab_is_unavailable_not_an_error():
    listing = lister(FakeYtdlp(no_streams=True)).list_tiles(CHANNEL, "streams", 24)
    assert listing.available is False
    assert listing.tiles == []


def test_a_bot_check_is_not_swallowed():
    fake = FakeYtdlp(error=ProbeError("bot_check", "Sign in to confirm you're not a bot"))
    with pytest.raises(ProbeError) as error:
        lister(fake).list_tiles(CHANNEL, "videos", 24)
    assert error.value.kind == "bot_check"


def test_the_yt_dlp_error_for_a_missing_tab_becomes_no_tab():
    import re

    from ytp import channel_videos

    assert channel_videos._NO_TAB.search("This channel does not have a streams tab")
    assert not re.search(channel_videos._NO_TAB, "This channel does not have a shorts tab")


def test_the_listing_is_complete_when_yt_dlp_gave_fewer_than_asked():
    tool = lister(FakeYtdlp(videos=[entry(n) for n in range(1, 11)]))
    assert tool.list_tiles(CHANNEL, "videos", 48).complete is True
    assert tool.list_tiles(CHANNEL, "videos", 10).complete is False


# --- paging and the cache ---------------------------------------------------------------------


class CountingLister:
    """Stands in for the ChannelLister: `total` videos, every call counted."""

    def __init__(self, total=200, delay=0.0, available=True):
        self.total = total
        self.delay = delay
        self.available = available
        self.calls: list[tuple[str, str, int]] = []
        self.lock = threading.Lock()

    def list_tiles(self, channel_id, tab, limit):
        with self.lock:
            self.calls.append((channel_id, tab, limit))
        if self.delay:
            time.sleep(self.delay)
        if not self.available:
            return TileListing([], 0, True, available=False)
        count = min(self.total, limit)
        tiles = [TileEntry(vid(n), f"Video {n}", 60, n, None, False) for n in range(1, count + 1)]
        return TileListing(tiles, count, self.total <= limit)


def test_pages_of_24_come_newest_first_and_scrolling_does_not_list_again():
    fake = CountingLister(total=200)
    tiles = ChannelTiles(fake)
    first = tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    assert [t.video_id for t in first.tiles] == [vid(n) for n in range(1, 25)]
    assert first.more is True
    second = tiles.page(CHANNEL, "videos", 24, PAGE_SIZE)
    assert second.tiles[0].video_id == vid(25)
    assert len(fake.calls) == 1, "the second page came from the cache"
    assert fake.calls[0][2] >= FIRST_RAW


def test_the_listing_grows_when_a_page_is_past_the_cache():
    fake = CountingLister(total=500)
    tiles = ChannelTiles(fake)
    tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    page = tiles.page(CHANNEL, "videos", 96, PAGE_SIZE)
    assert page.tiles[0].video_id == vid(97)
    asked = [call[2] for call in fake.calls]
    assert asked == sorted(asked)
    assert asked[-1] > asked[0]


def test_the_last_page_says_there_is_no_more_and_an_empty_one_follows():
    fake = CountingLister(total=30)
    tiles = ChannelTiles(fake)
    last = tiles.page(CHANNEL, "videos", 24, PAGE_SIZE)
    assert len(last.tiles) == 6
    assert last.more is False
    beyond = tiles.page(CHANNEL, "videos", 48, PAGE_SIZE)
    assert beyond.tiles == []
    assert beyond.more is False


def test_at_most_a_thousand_tiles_are_served():
    fake = CountingLister(total=5000)
    tiles = ChannelTiles(fake)
    page = tiles.page(CHANNEL, "videos", MAX_TILES - 10, PAGE_SIZE)
    assert len(page.tiles) == 10
    assert page.more is False
    assert tiles.page(CHANNEL, "videos", MAX_TILES, PAGE_SIZE).tiles == []


def test_the_cache_lives_ten_minutes_and_each_tab_has_its_own():
    clock = Clock()
    fake = CountingLister()
    tiles = ChannelTiles(fake, clock=clock)
    tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    tiles.page(CHANNEL, "streams", 0, PAGE_SIZE)
    assert [c[1] for c in fake.calls] == ["videos", "streams"]
    clock.now += 599
    tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    assert len(fake.calls) == 2
    clock.now += 2
    tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    assert len(fake.calls) == 3


def test_one_listing_at_a_time_per_channel():
    fake = CountingLister(delay=0.2)
    tiles = ChannelTiles(fake)
    results = []

    def ask():
        results.append(tiles.page(CHANNEL, "videos", 0, PAGE_SIZE))

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 4
    assert len(fake.calls) == 1, "the others waited for the first listing and used its cache"


def test_two_channels_are_listed_independently():
    fake = CountingLister()
    tiles = ChannelTiles(fake)
    tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    tiles.page(OTHER_CHANNEL, "videos", 0, PAGE_SIZE)
    assert len(fake.calls) == 2


def test_an_unavailable_tab_is_remembered_and_not_asked_again():
    fake = CountingLister(available=False)
    tiles = ChannelTiles(fake)
    page = tiles.page(CHANNEL, "streams", 0, PAGE_SIZE)
    assert page.available is False
    assert page.tiles == []
    assert page.more is False
    tiles.page(CHANNEL, "streams", 0, PAGE_SIZE)
    assert len(fake.calls) == 1


def test_a_failed_listing_is_not_cached():
    class Failing(CountingLister):
        def list_tiles(self, channel_id, tab, limit):
            self.calls.append((channel_id, tab, limit))
            raise ProbeError("bot_check", "Sign in")

    fake = Failing()
    tiles = ChannelTiles(fake)
    for _ in range(2):
        with pytest.raises(ProbeError):
            tiles.page(CHANNEL, "videos", 0, PAGE_SIZE)
    assert len(fake.calls) == 2


def test_filtered_entries_make_the_listing_ask_for_more():
    class Sparse(CountingLister):
        """Every second entry is filtered out: 24 tiles need about 48 raw entries."""

        def list_tiles(self, channel_id, tab, limit):
            self.calls.append((channel_id, tab, limit))
            kept = [n for n in range(1, min(limit, 400) + 1) if n % 2 == 0]
            return TileListing(
                [TileEntry(vid(n), f"V{n}", 60, None, None, False) for n in kept],
                min(limit, 400),
                limit >= 400,
            )

    fake = Sparse()
    page = ChannelTiles(fake).page(CHANNEL, "videos", 0, PAGE_SIZE)
    assert len(page.tiles) == PAGE_SIZE
    assert len(fake.calls) >= 1


def test_the_cache_is_bounded():
    fake = CountingLister(total=5)
    tiles = ChannelTiles(fake, entries=3)
    for number in range(6):
        tiles.page("UC" + str(number) * 22, "videos", 0, PAGE_SIZE)
    assert len(tiles._cache) == 3
    assert len(tiles._locks) <= 6


def test_an_unknown_tab_is_refused():
    with pytest.raises(ValueError, match="unknown tab"):
        ChannelTiles(CountingLister()).page(CHANNEL, "shorts", 0, PAGE_SIZE)


# --- the route ----------------------------------------------------------------------------------


def youtube_adapter() -> FakeAdapter:
    return FakeAdapter(
        spec_for(
            "youtube",
            kinds=("youtube",),
            default_target="video",
            thumbnail_hosts=("i.ytimg.com",),
        )
    )


def wire(base, lister=None):
    app = base.app
    service = SearchService(
        fake_registry(youtube_adapter()), app.state.settings, lambda: app.state.db, context()
    )
    app.state.search = service
    fake = lister or CountingLister(total=60)
    app.state.channel_tiles = ChannelTiles(fake)
    return service, fake


def tiles_request(client, **body):
    return client.post("/api/channel/tiles", json=body)


def remember_hit(service, item_id="hitvideo001", channel_id=CHANNEL):
    service.hit_index.put(
        ("youtube", item_id), HitRef("channel", channel_id=channel_id, title="The Channel")
    )


def follow(base, account, channel_id=CHANNEL, name="The Channel"):
    sub, _ = subscriptions.add(base.app.state.db, channel_id, name, 0, "video", False, None)
    accounts.follow(base.app.state.db, "channel", sub.id, account.id)
    return sub


def test_a_hit_of_a_recent_search_names_the_channel(tmp_path):
    with auth_running(tmp_path) as base:
        service, fake = wire(base)
        remember_hit(service)
        boss = client_for(base, "boss")
        reply = tiles_request(boss, source="youtube", item_id="hitvideo001")
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert len(body["tiles"]) == PAGE_SIZE
        assert body["more"] is True
        assert body["available"] is True
        assert body["channel"]["name"] == "The Channel"
        assert fake.calls[0][0] == CHANNEL, "the id came from the server's hit index"


def test_a_tile_is_a_hit_the_download_dialog_takes(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        remember_hit(service)
        boss = client_for(base, "boss")
        tile = tiles_request(boss, source="youtube", item_id="hitvideo001").json()["tiles"][0]
        assert tile["source"] == "youtube"
        assert tile["item_id"] == vid(1)
        assert tile["kind"] == "youtube"
        assert tile["suggested_target"] == "video"
        assert tile["suggested_metadata"] == {"title": "Video 1", "channel": "The Channel"}
        assert tile["thumb"] is True
        assert tile["subscribe"] == "channel"
        assert tile["views"] == 1
        assert "thumbnail_url" not in tile, "the page never sees an address"
        assert "channel_id" not in tile, "the page never sees a channel id"
        assert tile["page_url"] == f"https://www.youtube.com/watch?v={vid(1)}"


def test_the_page_never_names_a_channel_by_its_id(tmp_path):
    with auth_running(tmp_path) as base:
        service, fake = wire(base)
        remember_hit(service)
        boss = client_for(base, "boss")
        for body in (
            {"channel_id": CHANNEL},
            {"source": "youtube", "item_id": "hitvideo001", "channel_id": OTHER_CHANNEL},
            {"subscription": 1, "channel_id": CHANNEL},
        ):
            assert tiles_request(boss, **body).status_code == 422, body
        assert fake.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"subscription": 1, "source": "youtube", "item_id": "hitvideo001"},
        {"source": "youtube"},
        {"item_id": "hitvideo001"},
        {"subscription": "1"},
        {"subscription": True},
        {"source": "youtube", "item_id": "hitvideo001", "tab": "shorts"},
        {"source": "youtube", "item_id": "hitvideo001", "limit": 0},
        {"source": "youtube", "item_id": "hitvideo001", "limit": 500},
        {"source": "youtube", "item_id": "hitvideo001", "offset": -1},
        {"source": "youtube", "item_id": "hitvideo001", "offset": MAX_TILES + 1},
    ],
)
def test_a_bad_request_is_a_422(tmp_path, body):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        remember_hit(service)
        assert tiles_request(client_for(base, "boss"), **body).status_code == 422


def test_an_unknown_or_forgotten_hit_or_source_is_a_404(tmp_path):
    with auth_running(tmp_path) as base:
        service, fake = wire(base)
        boss = client_for(base, "boss")
        remember_hit(service)
        for body in (
            {"source": "youtube", "item_id": "neverseen001"},
            {"source": "nosuchsource", "item_id": "hitvideo001"},
            {"source": "youtube", "item_id": "bad id/with slash"},
        ):
            assert tiles_request(boss, **body).status_code == 404, body
        assert fake.calls == []


def test_a_hit_without_a_channel_is_a_404(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        service.hit_index.put(
            ("youtube", "podcasthit01"),
            HitRef("podcast", feed_url="https://feeds.example.org/x.xml"),
        )
        assert (
            tiles_request(
                client_for(base, "boss"), source="youtube", item_id="podcasthit01"
            ).status_code
            == 404
        )


def test_you_must_be_signed_in(tmp_path):
    with auth_running(tmp_path) as base:
        service, fake = wire(base)
        remember_hit(service)
        nobody = client_for(base, None)
        assert tiles_request(nobody, source="youtube", item_id="hitvideo001").status_code == 401
        assert fake.calls == []


def test_a_subscription_is_opened_by_its_follower_and_by_an_admin_only(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base)
        alice = add_account(base, "alice")
        bob = add_account(base, "bob")
        sub = follow(base, alice)
        alice_client = client_for(base, alice)
        reply = tiles_request(alice_client, subscription=sub.id)
        assert reply.status_code == 200, reply.text
        assert reply.json()["channel"]["subscription_id"] == sub.id
        assert tiles_request(client_for(base, bob), subscription=sub.id).status_code == 404, (
            "never 403"
        )
        assert tiles_request(client_for(base, "boss"), subscription=sub.id).status_code == 200
        assert tiles_request(alice_client, subscription=999).status_code == 404


def test_a_podcast_subscription_id_is_no_channel(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base)
        assert tiles_request(client_for(base, "boss"), subscription=424242).status_code == 404


def test_a_channel_the_account_follows_says_so_for_a_hit_too(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        remember_hit(service)
        alice = add_account(base, "alice")
        sub = follow(base, alice)
        mine = tiles_request(
            client_for(base, alice), source="youtube", item_id="hitvideo001"
        ).json()
        assert mine["channel"]["subscription_id"] == sub.id
        other = tiles_request(
            client_for(base, "boss"), source="youtube", item_id="hitvideo001"
        ).json()
        assert other["channel"]["subscription_id"] is None


def test_the_tiles_of_the_second_page_and_the_streams_tab(tmp_path):
    with auth_running(tmp_path) as base:
        service, fake = wire(base)
        remember_hit(service)
        boss = client_for(base, "boss")
        page = tiles_request(boss, source="youtube", item_id="hitvideo001", offset=24).json()
        assert page["tiles"][0]["item_id"] == vid(25)
        streams = tiles_request(boss, source="youtube", item_id="hitvideo001", tab="streams").json()
        assert streams["tab"] == "streams"
        assert {call[1] for call in fake.calls} == {"videos", "streams"}


def test_a_channel_without_a_streams_tab_is_available_false(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base, CountingLister(available=False))
        remember_hit(service)
        body = tiles_request(
            client_for(base, "boss"), source="youtube", item_id="hitvideo001", tab="streams"
        ).json()
        assert body["available"] is False
        assert body["tiles"] == []


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("bot_check", 502),
        ("not_found", 404),
        ("network", 502),
        ("timeout", 504),
        ("busy", 429),
        ("weird", 502),
    ],
)
def test_a_failed_lookup_is_the_usual_error_with_its_kind(tmp_path, kind, status):
    class Failing(CountingLister):
        def list_tiles(self, channel_id, tab, limit):
            raise ProbeError(kind, f"message for {kind}")

    with auth_running(tmp_path) as base:
        service, _ = wire(base, Failing())
        remember_hit(service)
        reply = tiles_request(client_for(base, "boss"), source="youtube", item_id="hitvideo001")
        assert reply.status_code == status
        assert reply.json() == {"detail": f"message for {kind}", "kind": kind}


@pytest.fixture(autouse=True)
def _no_download_workers(monkeypatch):
    """The jobs these tests queue must stay queued: the app's real worker threads would pick one
    up and fail it under the test's feet (a flaky `KeyError: 'state'`, #151)."""
    stop_download_workers(monkeypatch)


def test_the_downloaded_and_queued_videos_are_marked(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        remember_hit(service)
        db = base.app.state.db
        done = jobs.submit_job(db, "youtube", vid(1), "{}")[0]
        jobs.transition(db, done.id, "downloading", expected=("queued",))
        jobs.transition(db, done.id, "organizing", expected=("downloading",))
        jobs.transition(db, done.id, "done", expected=("organizing",))
        jobs.submit_job(db, "youtube", vid(2), "{}")  # queued
        failed = jobs.submit_job(db, "youtube", vid(3), "{}")[0]
        jobs.transition(db, failed.id, "failed", expected=("queued",))
        jobs.submit_job(db, "youtube", vid(4) + "@podcast", "{}")  # another target: not this video
        marked = {
            t["item_id"]: t
            for t in tiles_request(
                client_for(base, "boss"), source="youtube", item_id="hitvideo001"
            ).json()["tiles"]
        }
        assert marked[vid(1)]["state"] == "done"
        assert marked[vid(1)]["can_redownload"] is True
        assert marked[vid(2)]["state"] == "active"
        assert marked[vid(2)]["can_redownload"] is False
        assert "state" not in marked[vid(3)], "a failed job is sent again, no mark"
        assert "state" not in marked[vid(4)]
        assert "state" not in marked[vid(5)]


def test_states_for_is_one_query_per_chunk_and_ignores_other_job_types(tmp_path):
    with auth_running(tmp_path) as base:
        db = base.app.state.db
        jobs.submit_job(db, "youtube", "abcdefghijk", "{}")
        jobs.submit_job(db, "direct", "abcdefghijl", "{}")
        ids = [f"id{n:09d}" for n in range(900)] + ["abcdefghijk", "abcdefghijl"]
        assert jobs.states_for(db, "youtube", ids) == {"abcdefghijk": "active"}
        assert jobs.states_for(db, "youtube", []) == {}


def test_the_pictures_are_only_those_of_the_tiles_the_server_listed(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        remember_hit(service)
        tiles_request(client_for(base, "boss"), source="youtube", item_id="hitvideo001")
        index = service.thumb_index
        target = index.lookup("youtube", vid(1))
        assert target is not None
        assert target.url == f"https://i.ytimg.com/vi/{vid(1)}/mqdefault.jpg"
        assert index.lookup("youtube", "NeverListed1") is None, "an id nobody listed has no address"


def test_a_tile_picture_never_widens_the_allowed_hosts(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        spec = service.spec("youtube")
        hosts_before = spec.thumbnail_hosts
        remember_hit(service)
        tiles_request(client_for(base, "boss"), source="youtube", item_id="hitvideo001")
        assert service.spec("youtube").thumbnail_hosts == hosts_before == ("i.ytimg.com",)


def test_without_the_search_service_the_route_says_503(tmp_path):
    with auth_running(tmp_path) as base:
        base.app.state.search = None
        assert (
            tiles_request(client_for(base, "boss"), source="youtube", item_id="x" * 11).status_code
            == 503
        )


def test_the_tile_hits_can_be_named_for_a_download_and_a_subscription(tmp_path):
    with auth_running(tmp_path) as base:
        service, _ = wire(base)
        remember_hit(service)
        tiles_request(client_for(base, "boss"), source="youtube", item_id="hitvideo001")
        ref = service.hit_index.get(("youtube", vid(3)))
        assert ref is not None
        assert ref.kind == "channel"
        assert ref.channel_id == CHANNEL


# --- an address from the input page ---------------------------------------------------------------


class Resolver:
    """What `ChannelResolver.resolve` gives: the channel of an address, without yt-dlp."""

    def __init__(self, error=None):
        self.asked = []
        self.error = error

    async def resolve(self, ref):
        self.asked.append((ref.kind, ref.value))
        if self.error is not None:
            raise self.error
        return Channel(CHANNEL, "Resolved Channel", None)


def with_resolver(base, error=None):
    _service, fake = wire(base)
    resolver = Resolver(error)
    base.app.state.channels = resolver
    return resolver, fake


@pytest.mark.parametrize(
    ("address", "kind", "value"),
    [
        (f"https://www.youtube.com/channel/{CHANNEL}", "id", CHANNEL),
        (CHANNEL, "id", CHANNEL),
        ("https://www.youtube.com/@Blender", "handle", "@Blender"),
        ("https://www.youtube.com/watch?v=aqz-KE-bpKQ", "video", "aqz-KE-bpKQ"),
        ("https://youtu.be/aqz-KE-bpKQ", "video", "aqz-KE-bpKQ"),
    ],
)
def test_a_pasted_address_is_resolved_by_the_server_and_its_tiles_listed(
    tmp_path, address, kind, value
):
    with auth_running(tmp_path) as base:
        resolver, fake = with_resolver(base)
        reply = tiles_request(client_for(base, "boss"), channel=address)
        assert reply.status_code == 200, reply.text
        assert resolver.asked == [(kind, value)]
        assert fake.calls[0][0] == CHANNEL, "the listing used the id the server's lookup gave"
        assert reply.json()["channel"]["name"] == "Resolved Channel"
        assert len(reply.json()["tiles"]) == PAGE_SIZE


def test_the_lookup_is_made_once_while_the_pages_are_scrolled(tmp_path):
    with auth_running(tmp_path) as base:
        resolver, _ = with_resolver(base)
        boss = client_for(base, "boss")
        for offset in (0, 24, 48):
            assert tiles_request(boss, channel=CHANNEL, offset=offset).status_code == 200
        assert tiles_request(boss, channel=CHANNEL, tab="streams").status_code == 200
        assert len(resolver.asked) == 1


def test_an_account_that_is_no_admin_may_open_a_pasted_channel_too(tmp_path):
    with auth_running(tmp_path) as base:
        with_resolver(base)
        bob = add_account(base, "bob")
        assert tiles_request(client_for(base, bob), channel=CHANNEL).status_code == 200


@pytest.mark.parametrize("address", ["hello", "https://example.org/x", "magnet:?xt=urn:btih:a", ""])
def test_an_address_that_is_no_channel_is_a_422_and_nothing_is_looked_up(tmp_path, address):
    with auth_running(tmp_path) as base:
        resolver, fake = with_resolver(base)
        assert tiles_request(client_for(base, "boss"), channel=address).status_code == 422
        assert resolver.asked == []
        assert fake.calls == []


def test_an_address_and_a_hit_at_once_are_refused(tmp_path):
    with auth_running(tmp_path) as base:
        with_resolver(base)
        reply = tiles_request(
            client_for(base, "boss"), channel=CHANNEL, source="youtube", item_id="hitvideo001"
        )
        assert reply.status_code == 422


@pytest.mark.parametrize(
    ("kind", "status"), [("not_found", 404), ("bot_check", 502), ("network", 502), ("timeout", 504)]
)
def test_an_address_that_cannot_be_resolved_says_why(tmp_path, kind, status):
    with auth_running(tmp_path) as base:
        with_resolver(base, ProbeError(kind, f"lookup {kind}"))
        reply = tiles_request(client_for(base, "boss"), channel=CHANNEL)
        assert reply.status_code == status
        assert reply.json() == {"detail": f"lookup {kind}", "kind": kind}


def test_a_failed_lookup_is_not_remembered(tmp_path):
    with auth_running(tmp_path) as base:
        resolver, _ = with_resolver(base, ProbeError("network", "down"))
        boss = client_for(base, "boss")
        assert tiles_request(boss, channel=CHANNEL).status_code == 502
        resolver.error = None
        assert tiles_request(boss, channel=CHANNEL).status_code == 200
        assert len(resolver.asked) == 2


def test_without_the_youtube_source_an_address_gives_a_503_not_a_crash(tmp_path):
    with auth_running(tmp_path) as base:
        resolver, _ = with_resolver(base)
        base.app.state.search = SearchService(
            fake_registry(), base.app.state.settings, lambda: base.app.state.db, context()
        )
        assert tiles_request(client_for(base, "boss"), channel=CHANNEL).status_code == 503
        assert resolver.asked
