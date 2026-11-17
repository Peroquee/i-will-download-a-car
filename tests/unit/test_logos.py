"""Subscription logos (issue #133): the magic-byte check, the stored file, the routes and the
30-day refresh. YouTube's avatar extraction is tested with the channel lookup in
`test_subscriptions.py`; the podcast feed image itself in `test_podcasts.py`."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from tests.helpers.accounts_app import add_account, client_for
from tests.helpers.accounts_app import running as auth_running
from tests.helpers.app import ENV
from tests.helpers.images import GIF, HTML, JPEG, SVG, WEBP, png
from tests.unit.test_podcasts import item, rss
from ytp import accounts, subscriptions
from ytp.channels import Channel, ChannelResolver
from ytp.config import Settings
from ytp.db import Database
from ytp.logos import (
    MAX_LOGO_BYTES,
    SUBSCRIBE_DEADLINE_SECONDS,
    LogoService,
    logo_path,
    remove,
    save,
    sniff_image,
)
from ytp.main import create_app
from ytp.podcasts import PodcastFeedClient
from ytp.safefetch import Fetched, FetchError
from ytp.youtube import YoutubeProbe

CID = "UCsXVk37bltHxD1rDPwtNM8Q"
AVATAR = "https://yt3.example/avatar=s0?token=secret"
FEED = "https://podcast.example/feed.xml"
COVER = "https://cdn.example/cover.jpg"
PICTURE = png()


def channel_with_avatar():
    return {
        "_type": "playlist",
        "channel_id": CID,
        "channel": "Kurzgesagt - In a Nutshell",
        "title": "Kurzgesagt - In a Nutshell - Videos",
        "thumbnails": [
            {"url": AVATAR, "id": "avatar_uncropped"},
            {"url": "https://yt3.example/small=s88", "width": 88, "height": 88},
        ],
    }


def podcast_feed():
    image = f'<itunes:image href="{COVER}"/>'
    return rss(item("g1", "One", "Mon, 02 Nov 2026 10:00:00 +0000"), image=image)


class FakeImageFetcher:
    """Stands in for SafeFetcher: one picture, or an error. Records every call."""

    def __init__(self, body=PICTURE, error=None, content_type="image/png"):
        self.body = body
        self.error = error
        self.content_type = content_type
        self.calls: list[tuple[str, str, int]] = []
        self.deadlines: list[float | None] = []

    def fetch_bytes(self, url, *, kind, max_bytes, **options):
        self.calls.append((kind, url, max_bytes))
        self.deadlines.append(options.get("deadline_seconds"))
        if self.error is not None:
            raise self.error
        return Fetched(url, self.content_type, self.body, len(self.body))


class FakeResolver:
    def __init__(self, avatar=AVATAR):
        self.avatar = avatar
        self.calls = 0

    def resolve_blocking(self, ref):
        self.calls += 1
        return Channel(ref.value, "Kurzgesagt", self.avatar)


# --- the bytes -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (png(), ("image/png", ".png")),
        (JPEG, ("image/jpeg", ".jpg")),
        (WEBP, ("image/webp", ".webp")),
        (SVG, None),
        (HTML, None),
        (GIF, None),
        (b"", None),
    ],
)
def test_only_png_jpeg_and_webp_pass_the_magic_byte_check(data, expected):
    assert sniff_image(data) == expected


def test_a_picture_is_named_after_the_subscription_and_never_after_the_feed(tmp_path):
    assert save(tmp_path, "channel", 12, PICTURE).name == "channel-12.png"
    assert save(tmp_path, "podcast", 7, WEBP).name == "podcast-7.webp"
    assert logo_path(tmp_path, "channel", 12) == tmp_path / "channel-12.png"
    assert logo_path(tmp_path, "podcast", 7) == tmp_path / "podcast-7.webp"
    assert remove(tmp_path, "channel", 12) is True
    assert logo_path(tmp_path, "channel", 12) is None
    assert remove(tmp_path, "channel", 12) is False


def test_svg_html_a_gif_and_an_oversize_file_are_refused(tmp_path):
    for data in (SVG, HTML, GIF):
        assert save(tmp_path, "channel", 1, data) is None
    oversize = b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_LOGO_BYTES
    assert save(tmp_path, "channel", 1, oversize) is None
    assert logo_path(tmp_path, "channel", 1) is None


def test_the_content_type_stored_with_the_picture_is_the_one_detected(tmp_path):
    service = LogoService(None, tmp_path, channel_fetcher=FakeImageFetcher(WEBP))
    assert service.store("channel", 1, "https://yt3.example/a=s0") is True
    assert service.read("channel", 1) == (WEBP, "image/webp")


def test_the_server_content_type_is_not_trusted_and_a_disguised_svg_is_refused(tmp_path):
    lying = LogoService(
        None, tmp_path / "a", channel_fetcher=FakeImageFetcher(PICTURE, content_type="text/html")
    )
    assert lying.store("channel", 1, "https://yt3.example/a=s0") is True, "the bytes are a PNG"
    disguised = LogoService(
        None, tmp_path / "b", channel_fetcher=FakeImageFetcher(SVG, content_type="image/png")
    )
    assert disguised.store("channel", 2, "https://yt3.example/b=s0") is False, "it is an SVG"


# --- fetching ------------------------------------------------------------------------------------


def test_a_failed_logo_fetch_keeps_the_subscription_without_a_logo(tmp_path):
    fetcher = FakeImageFetcher(error=FetchError("network", "the channel host is down"))
    with channel_app(tmp_path, fetcher=fetcher) as client:
        response = client.post("/api/subscriptions", json={"channel": CID})
        assert response.status_code == 201
        assert len(subscriptions.list_all(client.app.state.db)) == 1
        assert client.get("/api/subscriptions").json()["subscriptions"][0]["logo"] is False
        assert client.get(f"/api/subscriptions/{response.json()['id']}/logo").status_code == 404


def test_subscribing_stores_the_channel_avatar_and_serves_it_from_the_app(tmp_path):
    with channel_app(tmp_path) as client:
        response = client.post("/api/subscriptions", json={"channel": CID})
        assert response.status_code == 201
        number = response.json()["id"]
        stored = client.app.state.settings.logo_dir / f"channel-{number}.png"
        assert stored.read_bytes() == PICTURE
        assert client.get("/api/subscriptions").json()["subscriptions"][0]["logo"] is True
        logo = client.get(f"/api/subscriptions/{number}/logo")
        assert logo.status_code == 200
        assert logo.content == PICTURE
        assert logo.headers["content-type"] == "image/png"
        assert logo.headers["x-content-type-options"] == "nosniff"
        assert "max-age" in logo.headers["cache-control"]
        # The fetch went through the image rules, over the channel egress, at most 2 MiB, and
        # with the short deadline of a subscribe request.
        assert client.app.state.logos.channel_fetcher.calls == [("image", AVATAR, MAX_LOGO_BYTES)]
        assert client.app.state.logos.channel_fetcher.deadlines == [SUBSCRIBE_DEADLINE_SECONDS]


def test_subscribing_a_podcast_stores_the_feed_image(tmp_path):
    with podcast_app(tmp_path) as client:
        response = client.post("/api/podcasts", json={"feed": FEED})
        assert response.status_code == 201
        number = response.json()["id"]
        stored = client.app.state.settings.logo_dir / f"podcast-{number}.png"
        assert stored.read_bytes() == PICTURE
        logo = client.get(f"/api/podcasts/{number}/logo")
        assert logo.status_code == 200
        assert logo.content == PICTURE
        assert client.get("/api/podcasts").json()["podcasts"][0]["logo"] is True


def test_removing_a_subscription_deletes_its_logo(tmp_path):
    with channel_app(tmp_path) as client:
        number = client.post("/api/subscriptions", json={"channel": CID}).json()["id"]
        stored = client.app.state.settings.logo_dir / f"channel-{number}.png"
        assert stored.is_file()
        assert client.delete(f"/api/subscriptions/{number}?everyone=1").status_code == 204
        assert not stored.exists()


def test_removing_a_podcast_deletes_its_logo(tmp_path):
    with podcast_app(tmp_path) as client:
        number = client.post("/api/podcasts", json={"feed": FEED}).json()["id"]
        stored = client.app.state.settings.logo_dir / f"podcast-{number}.png"
        assert stored.is_file()
        assert client.delete(f"/api/podcasts/{number}?everyone=1").status_code == 204
        assert not stored.exists()


def test_a_logo_is_refreshed_at_most_once_every_30_days(tmp_path):
    db = Database.open(tmp_path / "app.db")
    try:
        sub, _ = subscriptions.add(db, CID, "Kurzgesagt")
        moment = [datetime(2026, 11, 1, 12, 0, tzinfo=UTC)]
        resolver = FakeResolver()
        service = LogoService(
            db,
            tmp_path / "logos",
            channel_fetcher=FakeImageFetcher(),
            resolver=resolver,
            now=lambda: moment[0],
        )
        assert service.refresh_channel(sub) is True
        assert resolver.calls == 1
        fresh = subscriptions.get(db, sub.id)
        assert fresh.logo_fetched_at is not None
        assert service.refresh_channel(fresh) is False, "the stored logo is fresh"
        assert resolver.calls == 1
        moment[0] += timedelta(days=30)
        assert service.refresh_channel(fresh) is True
        assert resolver.calls == 2
    finally:
        db.close()


def test_a_channel_without_an_avatar_keeps_the_fallback(tmp_path):
    db = Database.open(tmp_path / "app.db")
    try:
        sub, _ = subscriptions.add(db, CID, "Kurzgesagt")
        resolver = FakeResolver(avatar=None)
        service = LogoService(
            db,
            tmp_path / "logos",
            channel_fetcher=FakeImageFetcher(),
            resolver=resolver,
        )
        assert service.refresh_channel(sub) is False
        assert service.has("channel", sub.id) is False
        assert resolver.calls == 1
        # The channel info has no avatar: it is not looked up again on every poll.
        assert service.refresh_channel(subscriptions.get(db, sub.id)) is False
        assert resolver.calls == 1
    finally:
        db.close()


def test_without_a_channel_fetcher_no_lookup_runs(tmp_path):
    """A socks5 yt-dlp proxy cannot be used by SafeFetcher; the poll must not do a useless
    lookup for a picture that could never be stored."""
    db = Database.open(tmp_path / "app.db")
    try:
        sub, _ = subscriptions.add(db, CID, "Kurzgesagt")
        resolver = FakeResolver()
        service = LogoService(db, tmp_path / "logos", channel_fetcher=None, resolver=resolver)
        assert service.refresh_channel(sub) is False
        assert resolver.calls == 0
    finally:
        db.close()


def test_a_failed_logo_is_retried_after_six_hours_not_on_every_poll(tmp_path):
    db = Database.open(tmp_path / "app.db")
    try:
        sub, _ = subscriptions.add(db, CID, "Kurzgesagt")
        moment = [datetime(2026, 11, 1, 12, 0, tzinfo=UTC)]
        fetcher = FakeImageFetcher(error=FetchError("not_found", "gone"))
        service = LogoService(
            db,
            tmp_path / "logos",
            channel_fetcher=fetcher,
            resolver=FakeResolver(),
            now=lambda: moment[0],
        )
        assert service.refresh_channel(sub) is False
        assert len(fetcher.calls) == 1
        fresh = subscriptions.get(db, sub.id)
        assert service.refresh_channel(fresh) is False
        assert len(fetcher.calls) == 1, "a failed attempt must not run on every poll"
        moment[0] += timedelta(hours=6)
        assert service.refresh_channel(fresh) is False
        assert len(fetcher.calls) == 2, "after the backoff it is tried again"
    finally:
        db.close()


def test_orphaned_logo_files_are_removed(tmp_path):
    db = Database.open(tmp_path / "app.db")
    try:
        kept, _ = subscriptions.add(db, CID, "Kept")
        save(tmp_path / "logos", "channel", kept.id, PICTURE)
        save(tmp_path / "logos", "channel", 999, PICTURE)  # no such row any more
        save(tmp_path / "logos", "podcast", 998, PICTURE)
        service = LogoService(db, tmp_path / "logos")
        assert service.prune_orphans() == 2
        assert service.has("channel", kept.id) is True
        assert service.has("channel", 999) is False
    finally:
        db.close()


# --- the route's access --------------------------------------------------------------------------


@pytest.mark.real_auth
def test_the_logo_route_has_the_access_of_the_subscription_list(tmp_path):
    with auth_running(tmp_path) as client:
        db = client.app.state.db
        sub, _ = subscriptions.add(db, CID, "Shared Channel")
        alice = add_account(client, "alice")
        bob = add_account(client, "bob")
        accounts.follow(db, "channel", sub.id, alice.id)
        save(client.app.state.settings.logo_dir, "channel", sub.id, PICTURE)
        location = f"/api/subscriptions/{sub.id}/logo"
        assert client_for(client, "boss").get(location).status_code == 200
        assert client_for(client, alice).get(location).status_code == 200
        assert client_for(client, bob).get(location).status_code == 404
        assert client_for(client, None).get(location).status_code in {401, 403}


# --- the apps of the API cases -------------------------------------------------------------------


class PodcastFetcher:
    """The feed and its picture, without the network; every other address is not found."""

    def __init__(self, feed: bytes, cover: bytes):
        self.feed = feed
        self.cover = cover
        self.calls: list[tuple[str, str]] = []

    def fetch_bytes(self, url, *, kind, max_bytes, **options):
        self.calls.append((kind, url))
        if kind == "feed":
            return Fetched(url, "application/rss+xml", self.feed, len(self.feed))
        if url == COVER:
            return Fetched(url, "image/png", self.cover, len(self.cover))
        raise FetchError("not_found", "not found (HTTP 404)")


def _client(tmp_path) -> TestClient:
    config = tmp_path / "config"
    config.mkdir()
    settings = Settings.from_env(
        {
            **ENV,
            "DATA_ROOT": str(tmp_path),
            "CONFIG_DIR": str(config),
            "SUBSCRIPTION_POLL_MINUTES": "0",
            "PODCAST_POLL_MINUTES": "0",
        }
    )
    client = TestClient(create_app(settings), base_url="http://nas.lan")
    return client


@contextlib.contextmanager
def channel_app(tmp_path, fetcher=None) -> Iterator[TestClient]:
    client = _client(tmp_path)
    client.__enter__()
    probe = YoutubeProbe(timeout=1.0, extract=lambda url, options: channel_with_avatar())
    resolver = ChannelResolver(probe, extract=probe._extract)
    client.app.state.youtube = probe
    client.app.state.channels = resolver
    client.app.state.logos.resolver = resolver
    client.app.state.logos.channel_fetcher = fetcher or FakeImageFetcher()
    try:
        yield client
    finally:
        client.__exit__(None, None, None)


@contextlib.contextmanager
def podcast_app(tmp_path) -> Iterator[TestClient]:
    client = _client(tmp_path)
    client.__enter__()
    fetcher = PodcastFetcher(podcast_feed(), PICTURE)
    feeds = PodcastFeedClient(fetcher)
    client.app.state.podcast_feeds = feeds
    client.app.state.podcast_worker.feeds = feeds
    client.app.state.podcast_poller.feeds = feeds
    client.app.state.logos.podcast_fetcher = fetcher
    try:
        yield client
    finally:
        client.__exit__(None, None, None)
