"""The podcast popup (issue #150): the feed's per-episode duration and picture, and
POST /api/podcast/tiles: the podcast named by a subscription or a feed address, the cache, the
paging, the marks, the pictures through the thumbnail service only. Fake feed fetcher; nothing
touches the network."""

from __future__ import annotations

import pytest

from tests.helpers.accounts_app import add_account, client_for
from tests.helpers.accounts_app import running as auth_running
from tests.helpers.clock import Clock
from tests.helpers.fake_search import FakeAdapter, context, fake_registry, spec_for
from tests.unit.test_podcasts import item, rss
from ytp import accounts, jobs, podcast_subscriptions
from ytp.podcast_tiles_api import FeedCache
from ytp.podcasts import PodcastFeedClient, parse_duration, parse_podcast
from ytp.safefetch import Fetched, FetchError
from ytp.search.service import SearchService

pytestmark = pytest.mark.real_auth

FEED = "https://feeds.example.org/show.xml"
COVER = "https://cdn.example.org/cover.jpg"
ITUNES_IMAGE = f'<itunes:image href="{COVER}"/>'


def episode_xml(number: int, *, duration="", picture="") -> str:
    extra = ""
    if duration:
        extra += f"<itunes:duration>{duration}</itunes:duration>"
    if picture:
        extra += f'<itunes:image href="{picture}"/>'
    day = 28 - number if number < 28 else 1
    return item(
        f"guid-{number}",
        f"Episode {number}",
        f"Tue, {day:02d} Oct 2026 10:00:00 +0000",
        f"https://cdn.example.org/e{number}.mp3",
        extra=extra,
    )


# --- the feed -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("3725", 3725),
        ("62:05", 3725),
        ("1:02:05", 3725),
        ("00:00:30", 30),
        (" 45 ", 45),
        ("", None),
        ("0", None),
        ("00:00", None),
        ("abc", None),
        ("1:2:3:4", None),
        ("-5", None),
        ("1.5", None),
        ("99999999", None),
        ("1:99999999", None),
    ],
)
def test_the_duration_of_an_episode(text, seconds):
    assert parse_duration(text) == seconds


def test_a_feed_gives_the_duration_and_the_picture_of_each_episode():
    data = rss(
        episode_xml(1, duration="1:02:05", picture="https://cdn.example.org/one.jpg"),
        episode_xml(2, duration="x"),
        episode_xml(3, picture="http://127.0.0.1/private.jpg"),
        image=ITUNES_IMAGE,
    )
    podcast = parse_podcast(data, FEED)
    by_title = {e.title: e for e in podcast.episodes}
    assert by_title["Episode 1"].duration == 3725
    assert by_title["Episode 1"].image_url == "https://cdn.example.org/one.jpg"
    assert by_title["Episode 2"].duration is None
    assert by_title["Episode 2"].image_url is None
    assert by_title["Episode 3"].duration is None
    assert podcast.image_url == COVER


# --- the route ----------------------------------------------------------------------------------


class FeedFetcher:
    def __init__(self, feed: bytes, error: Exception | None = None):
        self.feed = feed
        self.error = error
        self.calls: list[str] = []

    def fetch_bytes(self, url, *, kind, max_bytes, **options):
        self.calls.append(f"{kind} {url}")
        if self.error is not None:
            raise self.error
        if kind == "feed":
            return Fetched(str(url), "application/rss+xml", self.feed, len(self.feed))
        raise FetchError("not_found", "no picture")


def make_feed(count=60):
    """`count` episodes with their own guid, dated a few minutes apart, each with a duration."""
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    items = [
        item(
            f"g{n}",
            f"Episode {n}",
            f"{days[n % 7]}, {1 + (n % 28):02d} Feb 2025 10:{n % 60:02d}:00 +0000",
            f"https://cdn.example.org/e{n}.mp3",
            extra=f"<itunes:duration>{60 + n}</itunes:duration>",
        )
        for n in range(1, count + 1)
    ]
    return rss(*items, title="The Fake Hour", image=ITUNES_IMAGE)


def wire(base, feed: bytes | None = None, error=None):
    app = base.app
    service = SearchService(
        fake_registry(
            FakeAdapter(
                spec_for(
                    "podcastindex",
                    kinds=("podcast",),
                    default_target="podcast",
                    thumbnail_any_host=True,
                )
            )
        ),
        app.state.settings,
        lambda: app.state.db,
        context(),
    )
    app.state.search = service
    fetcher = FeedFetcher(feed if feed is not None else make_feed(), error)
    app.state.podcast_feeds = PodcastFeedClient(fetcher)
    app.state.feed_cache = FeedCache()
    return service, fetcher


def tiles(client, **body):
    return client.post("/api/podcast/tiles", json=body)


def test_a_pasted_feed_gives_its_episodes_as_tiles(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base)
        reply = tiles(client_for(base, "boss"), feed=FEED)
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert len(body["tiles"]) == 24
        assert body["more"] is True
        assert body["podcast"] == {"title": "The Fake Hour", "subscription_id": None, "logo": False}
        first = body["tiles"][0]
        assert first["source"] == "podcastindex"
        assert first["kind"] == "episode"
        assert len(first["item_id"]) == 40
        assert first["thumb"] is True
        assert first["duration_s"] >= 61
        assert isinstance(first["published"], int)
        assert "enclosure_url" not in first
        assert "guid" not in first


def test_the_episodes_are_newest_first_and_paged(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base)
        boss = client_for(base, "boss")
        pages = [tiles(boss, feed=FEED, offset=offset).json() for offset in (0, 24, 48)]
        flat = [t for page in pages for t in page["tiles"]]
        assert len(flat) == 60
        assert len({t["item_id"] for t in flat}) == 60
        stamps = [t["published"] for t in flat]
        assert stamps == sorted(stamps, reverse=True)
        assert [p["more"] for p in pages] == [True, True, False]


def test_the_feed_is_read_once_while_the_pages_are_scrolled(tmp_path):
    with auth_running(tmp_path) as base:
        _, fetcher = wire(base)
        boss = client_for(base, "boss")
        for offset in (0, 24, 48):
            assert tiles(boss, feed=FEED, offset=offset).status_code == 200
        assert [c for c in fetcher.calls if c.startswith("feed")] == [f"feed {FEED}"]


def test_the_cache_forgets_a_feed_after_ten_minutes():
    clock = Clock()
    cache = FeedCache(clock=clock)
    fetcher = FeedFetcher(make_feed(3))
    feeds = PodcastFeedClient(fetcher)
    cache.get(feeds, FEED)
    cache.get(feeds, FEED)
    assert len(fetcher.calls) == 1
    clock.now += 601
    cache.get(feeds, FEED)
    assert len(fetcher.calls) == 2


def test_each_tile_has_the_episodes_own_picture_else_the_shows_cover(tmp_path):
    data = rss(
        episode_xml(1, picture="https://cdn.example.org/own.jpg"),
        episode_xml(2),
        image=ITUNES_IMAGE,
    )
    with auth_running(tmp_path) as base:
        service, _ = wire(base, data)
        body = tiles(client_for(base, "boss"), feed=FEED).json()
        by_title = {t["title"]: t for t in body["tiles"]}
        own = service.thumb_index.lookup("podcastindex", by_title["Episode 1"]["item_id"])
        cover = service.thumb_index.lookup("podcastindex", by_title["Episode 2"]["item_id"])
        assert own.url == "https://cdn.example.org/own.jpg"
        assert cover.url == COVER
        assert service.thumb_index.lookup("podcastindex", "0" * 40) is None


def test_a_feed_without_any_picture_has_tiles_without_a_thumb(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, rss(episode_xml(1)))
        (tile,) = tiles(client_for(base, "boss"), feed=FEED).json()["tiles"]
        assert "thumb" not in tile


def test_the_marks_of_a_downloaded_and_a_queued_episode(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, rss(episode_xml(1), episode_xml(2), episode_xml(3), image=ITUNES_IMAGE))
        boss = client_for(base, "boss")
        found = {t["title"]: t for t in tiles(boss, feed=FEED).json()["tiles"]}
        db = base.app.state.db
        done = jobs.submit_job(db, "podcast", found["Episode 1"]["item_id"], "{}")[0]
        jobs.transition(db, done.id, "downloading", expected=("queued",))
        jobs.transition(db, done.id, "organizing", expected=("downloading",))
        jobs.transition(db, done.id, "done", expected=("organizing",))
        jobs.submit_job(db, "podcast", found["Episode 2"]["item_id"], "{}")
        again = {t["title"]: t for t in tiles(boss, feed=FEED).json()["tiles"]}
        assert again["Episode 1"]["state"] == "done"
        assert again["Episode 1"]["can_redownload"] is True
        assert again["Episode 2"]["state"] == "active"
        assert "state" not in again["Episode 3"]


def test_a_subscription_is_opened_by_its_follower_and_an_admin_only(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base)
        alice = add_account(base, "alice")
        bob = add_account(base, "bob")
        sub, _ = podcast_subscriptions.add(base.app.state.db, FEED, "The Fake Hour")
        accounts.follow(base.app.state.db, "podcast", sub.id, alice.id)
        reply = tiles(client_for(base, alice), subscription=sub.id)
        assert reply.status_code == 200, reply.text
        assert reply.json()["podcast"]["subscription_id"] == sub.id
        assert tiles(client_for(base, bob), subscription=sub.id).status_code == 404
        assert tiles(client_for(base, "boss"), subscription=sub.id).status_code == 200
        assert tiles(client_for(base, alice), subscription=987654).status_code == 404


def test_a_pasted_feed_says_it_is_followed_only_to_a_follower(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base)
        alice = add_account(base, "alice")
        sub, _ = podcast_subscriptions.add(base.app.state.db, FEED, "The Fake Hour")
        accounts.follow(base.app.state.db, "podcast", sub.id, alice.id)
        assert (
            tiles(client_for(base, alice), feed=FEED).json()["podcast"]["subscription_id"] == sub.id
        )
        bob = add_account(base, "bob")
        assert tiles(client_for(base, bob), feed=FEED).json()["podcast"]["subscription_id"] is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"subscription": 1, "feed": FEED},
        {"feed": "not a feed address"},
        {"feed": "ftp://feeds.example.org/x.xml"},
        {"feed": "https://user:pw@feeds.example.org/x.xml"},
        {"feed": FEED, "feed_url": FEED},
        {"subscription": "1"},
        {"feed": FEED, "limit": 0},
        {"feed": FEED, "limit": 500},
        {"feed": FEED, "offset": -1},
    ],
)
def test_a_bad_request_is_a_422(tmp_path, body):
    with auth_running(tmp_path) as base:
        _, fetcher = wire(base)
        assert tiles(client_for(base, "boss"), **body).status_code == 422
        assert fetcher.calls == []


def test_you_must_be_signed_in(tmp_path):
    with auth_running(tmp_path) as base:
        _, fetcher = wire(base)
        assert tiles(client_for(base, None), feed=FEED).status_code == 401
        assert fetcher.calls == []


@pytest.mark.parametrize("kind", ["not_found", "timeout", "network", "blocked"])
def test_a_feed_that_cannot_be_read_says_why_like_the_probe_does(tmp_path, kind):
    from ytp.podcasts_api import STATUS

    with auth_running(tmp_path) as base:
        wire(base, error=FetchError(kind, "no way"))
        reply = tiles(client_for(base, "boss"), feed=FEED)
        assert reply.status_code == STATUS.get(kind, 502)
        assert reply.json()["detail"] == "no way"
        assert "kind" in reply.json()


def test_a_feed_that_is_no_feed_is_an_error_and_not_cached(tmp_path):
    with auth_running(tmp_path) as base:
        _, fetcher = wire(base, b"<html>not a feed</html>")
        boss = client_for(base, "boss")
        assert tiles(boss, feed=FEED).status_code >= 400
        tiles(boss, feed=FEED)
        assert len([c for c in fetcher.calls if c.startswith("feed")]) == 2


def test_an_empty_feed_has_no_tiles(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, rss(title="Empty"))
        body = tiles(client_for(base, "boss"), feed=FEED).json()
        assert body["tiles"] == []
        assert body["more"] is False
