"""Robot Framework + SeleniumLibrary against the real app (issue #60).

    YTP_UI_TESTS=1 pytest tests/ui/test_c60_ui_robot.py

The app runs in this process on a free localhost port
(with stand-ins for YouTube and downloads, and a fake qBittorrent for the magnet form), and
Robot drives Chrome. In the `test:ui` job that is a pinned `selenium/standalone-chrome` service
(`YTP_UI_SELENIUM_URL`): the app then listens on all addresses (`YTP_UI_BIND=0.0.0.0`) and the
browser reaches it under the job container's address (`YTP_UI_HOST`). Locally Chromium and
chromedriver must be on PATH and the app stays on 127.0.0.1.

Reports: `reports/robot/output.xml`, `log.html`, `report.html`, `junit.xml` (CI artifacts).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn

from tests.helpers.accounts_app import ADMIN, PASSWORD, fast_hash
from tests.helpers.fake_qbittorrent import PASSWORD as QBIT_PASSWORD
from tests.helpers.fake_qbittorrent import USER as QBIT_USER
from tests.helpers.fake_qbittorrent import FakeQbittorrent
from tests.helpers.fake_search import (
    BROKEN_PICTURE,
    POSTER_PICTURE,
    FakeAdapter,
    context,
    fake_registry,
    many_adapter,
    mediathek_adapter,
    pictures_adapter,
    podcasts_adapter,
    result,
    spec_for,
)
from tests.helpers.images import png
from tests.helpers.net import free_port
from ytp import accounts, alertlog, logos, mediathek_core, subscriptions
from ytp import jobs as job_store
from ytp.channel_tiles import ChannelTiles, PlaylistTileLister
from ytp.channel_videos import (
    CatalogueEntry,
    PlaylistEntry,
    PlaylistListing,
    TileEntry,
    TileListing,
)
from ytp.channels import Channel, ChannelResolver
from ytp.config import Settings
from ytp.main import create_app
from ytp.podcast_subscriptions import add as add_podcast_subscription
from ytp.podcasts import PodcastFeedClient
from ytp.reconciler import Reconciler
from ytp.safefetch import Fetched
from ytp.search.base import DownloadPlan
from ytp.search.service import SearchService
from ytp.thumbs import ThumbCache, ThumbService
from ytp.video_filter import VideoTraits
from ytp.youtube import VideoInfo

pytestmark = [
    pytest.mark.slow,
    pytest.mark.real_auth,  # the browser must see the real sign-in, not the test admin
    pytest.mark.skipif(
        os.environ.get("YTP_UI_TESTS") != "1",
        reason="set YTP_UI_TESTS=1 (needs chromium, chromedriver and robotframework)",
    ),
]

ROOT = Path(__file__).resolve().parents[2]
SUITES = Path(__file__).parent / "robot"
REPORTS = ROOT / "reports" / "robot"
ENV = {
    "MEDIA_DIR_MOVIES": "Filme",
    "MEDIA_DIR_SERIES": "Serien",
    "MEDIA_DIR_AUDIOBOOKS": "Hörbücher",
    "MEDIA_DIR_MUSIC": "Musik",
    "MEDIA_DIR_PODCASTS": "Podcasts",
    "MEDIA_DIR_YOUTUBE": "Youtube",
    "SUBSCRIPTION_POLL_MINUTES": "0",
    "PODCAST_POLL_MINUTES": "0",
}


class StandInProbe:
    timeout = 1.0
    socket_timeout = 1.0
    proxy = None

    async def probe(self, ref):
        return VideoInfo(
            video_id=ref.video_id,
            url=ref.url,
            title="Big Buck Bunny",
            channel="Blender Foundation",
            channel_id="UCSMOQeBJ2RAnuFungnQOxLg",
            duration=635,
            thumbnail="",
        )


class StandInChannels(ChannelResolver):
    """The channel lookup: a video's channel as before; a channel id (the search's "Subscribe to
    channel", #136) is answered without yt-dlp."""

    async def resolve(self, ref):
        if ref.kind == "id":
            return Channel(ref.value, "Search Hit Channel", None)
        return await super().resolve(ref)


class StandInTiles:
    """The tiles of a channel popup (#150): 60 videos per channel (ids `pop00000001` ...), a day
    apart; the search hit's channel also has two finished live streams."""

    def list_tiles(self, channel_id, tab, limit):
        now = int(time.time())
        if tab == "streams":
            if channel_id != SEARCH_CHANNEL:
                return TileListing([], 0, True, available=False)
            tiles = [
                TileEntry(
                    f"str{n:08d}",
                    f"Finished stream {n}",
                    5400,
                    12000 * n,
                    now - n * 7 * 86400,
                    True,
                )
                for n in (1, 2)
            ]
            return TileListing(tiles, 3, True)
        count = min(60, limit)
        tiles = [
            TileEntry(
                f"pop{n:08d}",
                f"Popup video {n} with a title long enough to need two lines in a narrow tile",
                300 + n,
                1_000_000 + n,
                now - n * 86400,
                False,
            )
            for n in range(1, count + 1)
        ]
        return TileListing(tiles, count, count < limit)


UI_PLAYLIST = "PLuitestplaylist00000000000000000000"


class StandInPlaylist:
    """A public playlist (#156): 60 videos in a fixed order (ids `plv00000001` ...), two channels
    (the second is a YouTube Music "Topic" channel), a Short and a deleted video that are left out.
    Both faces of the lister: the popup's tiles and the whole list a paced run takes."""

    TITLE = "UI test playlist"

    @staticmethod
    def _channel(n):
        return "Blender Foundation" if n % 2 else "Orchester Beispiel - Topic"

    def list_playlist(self, playlist_id, limit):
        entries = [
            PlaylistEntry(
                f"plv{n:08d}",
                f"Playlist video {n} with a title long enough to need two lines in a narrow tile",
                self._channel(n),
                300 + n,
                1_000 + n,
                None,
                VideoTraits(duration=300 + n),
            )
            for n in range(1, 61)
        ]
        # a Short in the middle: the listing says so and it is left out of every list
        entries.insert(
            5,
            PlaylistEntry(
                "plv99999999", "A Short", "Blender Foundation", 30, 5, None,
                VideoTraits(duration=30, media_type="short"),
            ),
        )  # fmt: skip
        entries = entries[:limit]
        return PlaylistListing(self.TITLE, "UI Owner", entries, len(entries), len(entries) < limit)

    def list_playlist_tiles(self, playlist_id, limit):
        listing = self.list_playlist(playlist_id, limit)
        tiles = [
            TileEntry(e.video_id, e.title, e.duration, e.views, None, False, e.channel)
            for e in listing.entries
            if e.traits.media_type != "short"
        ]
        return TileListing(tiles, listing.raw, listing.complete, True, listing.title, listing.owner)


class NoDownload:
    def download(self, *args, **kwargs):
        if kwargs.get("rate_limit"):
            # A back-catalogue video (#137) "downloads" for a few seconds, so the run shows a
            # running download beside its waiting ones; a cancel of the job ends it at once.
            token = kwargs.get("cancel")
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline and not (token is not None and token.cancelled):
                time.sleep(0.1)
        raise RuntimeError("the UI test downloads nothing")


class StandInCatalogue:
    """The whole video list of a channel (#137): twelve videos to load, a Short and a live stream
    that are left out, no network."""

    def list_catalogue(self, channel_id, limit=5000):
        # the video ids depend on the channel, so two channels never share a video
        prefix = hashlib.sha1(channel_id.encode()).hexdigest()[:8]
        entries = [
            CatalogueEntry(
                f"{prefix}{number:03d}", f"Old video {number}", 900, VideoTraits(duration=900)
            )
            for number in range(1, 13)
        ]
        short = VideoTraits(duration=40, media_type="short")
        live = VideoTraits(live_status="was_live")
        entries.append(CatalogueEntry(f"{prefix}s01", "A Short", 40, short))
        entries.append(CatalogueEntry(f"{prefix}l01", "A live stream", 0, live))
        return entries


VIDEO_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
# The channel of the search's YouTube-like hit (#136): 22 characters after "UC".
SEARCH_CHANNEL = "UCSearchHitChannel_AbCd1"
MAGNET = "magnet:?xt=urn:btih:" + "e" * 40 + "&dn=Big%20Buck%20Bunny"


def search_service(app) -> SearchService:
    """The fake sources of the search suite (#95/#96): three hits and one source that times out.

    Nothing here uses the network (tests/helpers/fake_search.py); the torrent hit resolves to a
    magnet that the fake qBittorrent receives.
    """
    archive = FakeAdapter(
        spec_for(
            "archive",
            label="Archive",
            kinds=("torrent", "direct", "youtube"),
            allowed_hosts=("archive.example",),
            thumbnail_hosts=("i.ytimg.com",),  # the pictures of a channel popup's tiles (#150)
        ),
        results=[
            result(
                "archive",
                "hostile1",
                title="<img src=x onerror=alert(1)>",
                page_url="https://archive.example/item/hostile1",
                size_bytes=1234,
                kind="torrent",
                seeders=0,
                suggested_target="movies",
                suggested_metadata={
                    "title": "Hostile",
                    "year": 2024,
                    "artist": "Artist",
                    "album": "Album",
                },
            ),
            result(
                "archive",
                "magnet1",
                title="Big Buck Bunny",
                page_url="https://archive.example/item/magnet1",
                size_bytes=1234,
                kind="torrent",
                seeders=42,
                suggested_target="movies",
                suggested_metadata={
                    "title": "Big Buck Bunny",
                    "year": 2008,
                    "artist": "Artist",
                    "album": "Album",
                },
            ),
            result(
                "archive",
                "video1",
                title="Blender Open Movie",
                page_url="https://evil.example/item/video1",
                duration_s=635,
                kind="youtube",
                suggested_target="video",
                suggested_metadata={
                    "title": "Blender Open Movie",
                    "channel": "Blender",
                    "album": "Album",
                },
                channel_id=SEARCH_CHANNEL,  # "Subscribe to channel" on this video (#136)
            ),
        ],
    )
    archive.plans = {
        "magnet1": DownloadPlan("torrent", MAGNET, "Big Buck Bunny"),
        "video1": DownloadPlan("youtube", VIDEO_URL, "Blender Open Movie"),
        # the tiles of a channel popup are hits of this source (#150)
        **{
            f"pop{n:08d}": DownloadPlan(
                "youtube", f"https://www.youtube.com/watch?v=pop{n:08d}", f"Popup video {n}"
            )
            for n in range(1, 61)
        },
    }
    # The YouTube search source of the channel popup's tiles when the page names a channel by its
    # address or by a subscription (#150); it has no hits of its own here.
    youtube = FakeAdapter(
        spec_for(
            "youtube",
            label="YouTube",
            kinds=("youtube",),
            default_target="video",
            thumbnail_hosts=("i.ytimg.com",),
        ),
    )
    youtube.plans = {
        f"pop{n:08d}": DownloadPlan(
            "youtube", f"https://www.youtube.com/watch?v=pop{n:08d}", f"Popup video {n}"
        )
        for n in range(1, 61)
    }
    # the tiles of a playlist's popup (#156) are hits of the same source
    youtube.plans |= {
        f"plv{n:08d}": DownloadPlan(
            "youtube", f"https://www.youtube.com/watch?v=plv{n:08d}", f"Playlist video {n}"
        )
        for n in range(1, 61)
    }
    slow = FakeAdapter(spec_for("slow", label="Slow"), delay=5.0)
    off = FakeAdapter(spec_for("off", label="Off", enabled_by_default=False))
    return SearchService(
        fake_registry(
            archive,
            youtube,
            slow,
            off,
            mediathek_adapter(),
            many_adapter(),
            pictures_adapter(),
            # The podcast source answers "podcasts" only; its first two episodes are the ones the
            # stand-in feed really has (guids "one" and "two"), the rest only the directory knows.
            podcasts_adapter(gate="podcasts", real_guids=("one", "two")),
            # A source that needs an API key it does not have: listed, greyed out, never asked.
            FakeAdapter(
                spec_for("keyless", label="Keyless", kinds=("podcast",), default_target="podcast"),
                unavailable="api_key_missing",
            ),
        ),
        app.state.settings,
        lambda: app.state.db,
        context(),
        source_timeout=0.8,
    )


class StandInPictures:
    """The thumbnails' fetcher (#135): a solid-colour 16:9 picture per hit, a 2:3 one for the
    poster test (#145), and an HTML page for the one whose picture is meant to be broken.
    Nothing touches the network."""

    COLOURS = ((201, 162, 39), (79, 179, 191), (181, 139, 214), (232, 145, 58))

    def fetch_bytes(self, url, **options):
        name = str(url).rsplit("/", 1)[-1].split(".")[0].split("?")[0]
        if name == BROKEN_PICTURE:
            body = b"<!doctype html><title>not a picture</title>"
        elif name == POSTER_PICTURE:
            body = png(120, 180, self.COLOURS[sum(map(ord, name)) % len(self.COLOURS)])
        else:
            body = png(160, 90, self.COLOURS[sum(map(ord, name)) % len(self.COLOURS)])
        return Fetched(str(url), "image/png", body, len(body))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class OkWatchdog:
    def fetch_status(self):
        return {
            "state": "ok",
            "egress": "ok",
            "egress_country": "Switzerland",
            "last_poll": _now(),
            "since": "2026-11-07T09:00:00Z",
            "paused": False,
        }


class DownWatchdog:
    def fetch_status(self):
        return {
            "state": "down",
            "paused": True,
            "reason": "seeded by the UI test",
            "last_poll": _now(),
        }


class OkInternet:
    def refresh(self):
        return {"state": "ok", "checked_at": _now()}


class OfflineInternet:
    def refresh(self):
        return {"state": "offline", "checked_at": _now()}


RSS = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel><title>Seeded Podcast</title>
<item><title>Episode One</title><guid>one</guid>
<pubDate>Tue, 03 Nov 2026 10:00:00 +0000</pubDate>
<itunes:duration>1:02:05</itunes:duration><itunes:image href="https://img.pics.example/episode-one.png"/>
<enclosure url="https://example.invalid/one.mp3" type="audio/mpeg" length="12345"/></item>
<item><title>Episode Two</title><guid>two</guid>
<pubDate>Mon, 02 Nov 2026 10:00:00 +0000</pubDate>
<itunes:duration>45:10</itunes:duration>
<enclosure url="https://example.invalid/two.mp3" type="audio/mpeg" length="23456"/></item>
</channel></rss>"""


class StubFeedFetcher:
    def fetch_bytes(self, url, *, kind, max_bytes, **options):
        return Fetched(str(url), "application/rss+xml", RSS, len(RSS))


MAIN_APP: dict = {}  # the app of the main Robot run, for the check after it (#127)


def use_watchdog(app, stand_in) -> None:
    """Every part of the app that asks the VPN watchdog gets the stand-in, not only the status page.

    The alert monitor and the priority manager hold the client that the lifespan made, which never
    answers here. After four silent polls (about a minute) the monitor raised a
    "watchdog_silent" alert: the alert strip then popped into the top of every page of the running
    browser at a moment nobody chose, shifted the layout under a click and made a Robot case fail
    now and then (#127)."""
    app.state.watchdog_status = stand_in
    for name in ("monitor", "priority"):
        part = getattr(app.state, name, None)
        if part is not None:
            part.watchdog = stand_in


class StandInNtfy:
    """The ntfy server of the Robot cases (#153): takes every message and sends nothing anywhere.
    It replaces the sender of the app's notifier, which is off without NOTIFY_URL."""

    host = "ntfy"

    def notify(self, alert):
        pass

    def send_now(self, alert):
        return None

    def close(self, wait=3.0):
        pass


def start_server(app):
    """The app in a thread. `YTP_UI_BIND` and `YTP_UI_HOST` are for a browser in another
    container (CI): listen on all addresses, and name the address that browser can reach."""
    port = free_port()
    bind = os.environ.get("YTP_UI_BIND", "127.0.0.1")
    host = os.environ.get("YTP_UI_HOST", "127.0.0.1")
    server = uvicorn.Server(uvicorn.Config(app, host=bind, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.1)
    assert server.started, "the app did not start"
    return server, thread, f"http://{host}:{port}"


@pytest.fixture(scope="module")
def base_url(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("robot-app")
    (root / "config").mkdir()
    (root / "downloads").mkdir()
    for name in ("Filme", "Serien", "Hörbücher", "Musik", "Podcasts", "Youtube"):
        (root / name).mkdir()
    qbit = FakeQbittorrent().start()
    settings = Settings.from_env(
        {
            **ENV,
            "DATA_ROOT": str(root),
            "CONFIG_DIR": str(root / "config"),
            "APP_ADMIN_USER": ADMIN,
            "APP_ADMIN_PASSWORD_HASH": fast_hash(),
            "QBIT_URL": qbit.url,
            "QBIT_USER": QBIT_USER,
            "QBIT_PASSWORD": QBIT_PASSWORD,
        }
    )
    app = create_app(settings)
    # The reconciler would move the seeded queued magnets to `downloading` at its first run;
    # the queue-order test needs them to stay waiting (#85). Only this module's app is affected.
    reconciler_patch = pytest.MonkeyPatch()
    reconciler_patch.setattr(Reconciler, "_reconcile", lambda self, job, torrent, result: None)
    server, thread, url = start_server(app)
    app.state.youtube = StandInProbe()
    app.state.channels = StandInChannels(app.state.youtube)
    app.state.youtube_worker.downloader = NoDownload()
    app.state.backcatalog.lister = StandInCatalogue()
    app.state.channel_tiles = ChannelTiles(StandInTiles())
    app.state.playlist_tiles = ChannelTiles(PlaylistTileLister(StandInPlaylist()))
    app.state.playlist_runs.lister = StandInPlaylist()
    app.state.search = search_service(app)
    # The Mediathek client asks the search service it was made with, for the source "mediathekview"
    # (#154): the stand-in one, whose Mediathek source is called "mediathek".
    app.state.mediathek_client._service = app.state.search
    reconciler_patch.setattr(mediathek_core, "SOURCE", "mediathek")
    app.state.thumbs = ThumbService(
        app.state.search,
        ThumbCache(app.state.settings.thumb_dir),
        default_fetcher=StandInPictures(),
    )
    # The fake Mediathek episodes are queued but never fetched (#101).
    app.state.direct_worker.run_one = lambda: False
    use_watchdog(app, OkWatchdog())
    app.state.internet = OkInternet()
    app.state.notifier.alerter = StandInNtfy()
    app.state.podcast_feeds = PodcastFeedClient(StubFeedFetcher())
    if app.state.podcast_worker is not None:
        app.state.podcast_worker.feeds = app.state.podcast_feeds
    if app.state.podcast_poller is not None:
        app.state.podcast_poller.feeds = app.state.podcast_feeds
    # Subscription logos never leave the test app (#133): no channel resolver (the stand-in probe
    # has no avatar anyway) and the stub fetcher for both kinds. The seeded picture is written
    # straight to the logo folder below.
    stub_fetcher = StubFeedFetcher()
    app.state.logos = logos.LogoService(
        app.state.db,
        settings.logo_dir,
        channel_fetcher=stub_fetcher,
        podcast_fetcher=stub_fetcher,
        resolver=None,
    )
    for name in ("poller", "podcast_poller"):
        poller = getattr(app.state, name, None)
        if poller is not None:
            poller.logos = app.state.logos

    MAIN_APP["app"] = app
    db = app.state.db
    accounts.create_with_hash(db, "alice", fast_hash(), "user")
    admin = accounts.find(db, ADMIN)[0]
    alice = accounts.find(db, "alice")[0]
    channel, _ = subscriptions.add(db, "UC-SEEDED", "Seeded Channel")
    accounts.follow(db, "channel", channel.id, admin.id)
    accounts.follow(db, "channel", channel.id, alice.id)
    # The stored logo the screenshot of the subscriptions page shows (#133); no fetch in a test.
    logos.save(app.state.settings.logo_dir, "channel", channel.id, png())
    # A channel the "remove for everyone" case takes away, so Seeded Channel (with its logo)
    # is still on the page for the design guard's screenshots.
    removable, _ = subscriptions.add(db, "UC-REMOVABLE", "Removable Channel")
    accounts.follow(db, "channel", removable.id, admin.id)
    accounts.follow(db, "channel", removable.id, alice.id)
    # The channel whose Settings window the subscription cases open (their starting state is reset
    # through the API before each case; no other case touches it).
    settings_channel, _ = subscriptions.add(db, "UC-SETTINGS", "Settings Channel")
    accounts.follow(db, "channel", settings_channel.id, admin.id)
    # The channel whose back catalogue the subscription cases load (#137).
    for name in ("Catalogue Channel", "Guard Catalogue Channel"):
        catalogue_channel, _ = subscriptions.add(db, "UC-" + name.replace(" ", "-").upper(), name)
        accounts.follow(db, "channel", catalogue_channel.id, admin.id)
    # A video of the channel popup that is already downloaded (#150). No queued one: a waiting or
    # running download shows on the dashboard and changes the cancel buttons its suite counts.
    popup_done, _ = job_store.submit_job(
        db,
        "youtube",
        "pop00000002",
        json.dumps({"type": "youtube", "channel": "Blender", "title": "Popup video 2"}),
    )
    job_store.transition(db, popup_done.id, "done", expected=("queued",))
    podcast, _ = add_podcast_subscription(db, "https://example.org/seed.xml", "Seeded Podcast")
    accounts.follow(db, "podcast", podcast.id, admin.id)
    for number in range(1, 13):
        done, _ = job_store.submit_job(
            db,
            "youtube",
            f"seed-done-{number}",
            json.dumps({"type": "youtube", "channel": "Seeder", "title": f"Done {number}"}),
        )
        job_store.transition(db, done.id, "done", expected=("queued",))
    seeded_video, _ = job_store.submit_job(
        db,
        "youtube",
        "seed-video",
        json.dumps({"type": "youtube", "channel": "Seeder", "title": "Seeded Video"}),
    )
    job_store.mark_failed(db, seeded_video.id, "seeded failure")
    seeded_magnet, _ = job_store.submit_magnet_job(
        db, "b" * 40, json.dumps({"type": "movies", "title": "Seeded Magnet", "year": 2000})
    )
    job_store.mark_failed(db, seeded_magnet.id, "seeded failure")
    # An active download whose high priority the dashboard test switches on and off (#85).
    job_store.submit_magnet_job(
        db, "c" * 40, json.dumps({"type": "movies", "title": "Switchable Magnet", "year": 2001})
    )
    # A second waiting download: the dashboard test moves the queue with the keyboard (#85 B).
    job_store.submit_magnet_job(
        db, "d" * 40, json.dumps({"type": "movies", "title": "Queue Magnet", "year": 2002})
    )
    qbit.torrents.append(
        {
            "hash": "b" * 40,
            "name": "Seeded Magnet",
            "state": "downloading",
            "progress": 0.4,
            "size": 1000,
            "amount_left": 600,
            "save_path": str(root / "downloads"),
        }
    )
    qbit.torrents.append(
        {
            "hash": "c" * 40,
            "name": "Switchable Magnet",
            "state": "downloading",
            "progress": 0.4,
            "size": 1000,
            "amount_left": 600,
            "save_path": str(root / "downloads"),
        }
    )
    qbit.torrents.append(
        {
            "hash": "d" * 40,
            "name": "Queue Magnet",
            "state": "queuedDL",
            "progress": 0.0,
            "size": 1000,
            "amount_left": 1000,
            "save_path": str(root / "downloads"),
        }
    )
    # Two downloads the cancel cases work on (#128): one the admin owns and cancels, and one shared
    # with alice (the question names the other users; the case answers "No").
    cancel_me, _ = job_store.submit_magnet_job(
        db, "7" * 40, json.dumps({"type": "movies", "title": "Cancel Me Magnet", "year": 2003})
    )
    accounts.add_job_owner(db, cancel_me.id, admin.id)
    shared, _ = job_store.submit_magnet_job(
        db, "8" * 40, json.dumps({"type": "movies", "title": "Shared Magnet", "year": 2004})
    )
    accounts.add_job_owner(db, shared.id, admin.id)
    accounts.add_job_owner(db, shared.id, alice.id)
    for letter, name in (("7", "Cancel Me Magnet"), ("8", "Shared Magnet")):
        qbit.torrents.append(
            {
                "hash": letter * 40,
                "name": name,
                "state": "queuedDL",
                "progress": 0.0,
                "size": 1000,
                "amount_left": 1000,
                "save_path": str(root / "downloads"),
                "content_path": str(root / "downloads" / name),
            }
        )
    MAIN_APP["qbit"] = qbit
    for free in (4, 3):
        alertlog.add(db, "disk_low", "warning", "", "", {"free_percent": free, "free_gb": free})
    alertlog.add(db, "vpn_down", "error", "Seed VPN down", "The VPN is down.")
    alertlog.record_vpn_event(db, "ok", False, "")
    alertlog.record_vpn_event(db, "down", True, "seed")
    try:
        yield url
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        qbit.stop()
        reconciler_patch.undo()


@pytest.fixture(scope="module")
def down_base_url(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("robot-down-app")
    (root / "config").mkdir()
    (root / "downloads").mkdir()
    for name in ("Filme", "Serien", "Hörbücher", "Musik", "Podcasts", "Youtube"):
        (root / name).mkdir()
    settings = Settings.from_env(
        {
            **ENV,
            "DATA_ROOT": str(root),
            "CONFIG_DIR": str(root / "config"),
            "APP_ADMIN_USER": ADMIN,
            "APP_ADMIN_PASSWORD_HASH": fast_hash(),
        }
    )
    app = create_app(settings)
    server, thread, url = start_server(app)
    use_watchdog(app, DownWatchdog())
    app.state.internet = OfflineInternet()
    try:
        yield url
    finally:
        server.should_exit = True
        thread.join(timeout=15)


def _browser_tools() -> tuple[str, str]:
    if importlib.util.find_spec("robot") is None:
        pytest.fail(
            "robotframework is not installed; install requirements-ui.txt "
            "or run this through the test:ui job"
        )
    if os.environ.get("YTP_UI_SELENIUM_URL"):
        return "", ""  # the browser runs in the Selenium service, there is nothing to find here
    chrome = (
        shutil.which("chromium")
        or shutil.which("chromium-browser")
        or shutil.which("google-chrome")
    )
    driver = shutil.which("chromedriver")
    if chrome is None or driver is None:
        pytest.fail(
            "chromium and chromedriver are needed for the UI tests "
            "(Debian: apt install chromium chromium-driver)"
        )
    return chrome, driver


@pytest.mark.timeout(1200)
def run_robot(base_url, suites, output_dir, junit):
    chrome, driver = _browser_tools()
    output_dir.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "robot",
        "--outputdir",
        str(output_dir),
        "--xunit",
        str(junit),
        "--variable",
        f"BASE_URL:{base_url}",
        "--variable",
        f"ADMIN_USER:{ADMIN}",
        "--variable",
        f"ADMIN_PASSWORD:{PASSWORD}",
        "--variable",
        f"CHROME_BINARY:{chrome}",
        "--variable",
        f"CHROMEDRIVER:{driver}",
        "--variable",
        f"SELENIUM_URL:{os.environ.get('YTP_UI_SELENIUM_URL', '')}",
        # e.g. YTP_UI_ROBOT_ARGS="--suite '11 Auth Security'" to run one suite while developing
        *shlex.split(os.environ.get("YTP_UI_ROBOT_ARGS", "")),
        str(suites),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=1200, check=False)
    output = result.stdout + "\n" + result.stderr
    (output_dir / "console.log").write_text(output, encoding="utf-8")
    print(output)
    assert result.returncode == 0, output


@pytest.mark.timeout(1200)
def test_the_robot_ui_suite(base_url):
    run_robot(base_url, SUITES, REPORTS, REPORTS.parent / "junit-ui.xml")


def test_the_alert_monitor_asks_the_stand_in_watchdog_and_raises_no_alert_of_its_own(base_url):
    """#127: a monitor that still asks the real (silent) watchdog client raises a
    "watchdog_silent" alert about a minute into the run; the alert strip then appears on the open
    page at a random moment and a click lands beside its target. The stand-in must reach the
    monitor from the start."""
    from ytp.monitor import SILENT_POLLS

    app = MAIN_APP["app"]
    assert app.state.monitor.watchdog is app.state.watchdog_status
    assert app.state.priority.watchdog is app.state.watchdog_status
    for _ in range(SILENT_POLLS + 1):
        app.state.monitor.check_vpn()
    kinds = [row["kind"] for row in app.state.db.query("SELECT kind FROM alerts")]
    assert "watchdog_silent" not in kinds, kinds


def test_the_cancelled_download_of_the_robot_run_is_gone_from_qbittorrent(base_url):
    """#128: the Robot case cancelled "Cancel Me Magnet" and declined for "Shared Magnet": the
    first is `cancelled` (not failed) and its torrent was removed with its files, the second is
    untouched."""
    app, qbit = MAIN_APP["app"], MAIN_APP["qbit"]
    status = {
        row["external_id"]: row["status"]
        for row in app.state.db.query("SELECT external_id, status FROM jobs")
    }
    assert status["7" * 40] == "cancelled"
    assert status["8" * 40] == "queued"
    left = {t["hash"] for t in qbit.torrents}
    assert "7" * 40 not in left
    assert "8" * 40 in left
    [call] = [c for c in qbit.calls("torrents/delete") if c.form["hashes"] == ["7" * 40]]
    assert call.form["deleteFiles"] == ["true"]
    # The seeded failed jobs raised their "job failed" alerts; the cancelled one raised none.
    cancelled_id = app.state.db.query("SELECT id FROM jobs WHERE external_id = ?", ("7" * 40,))[0][
        "id"
    ]
    alerted = [
        json.loads(row["params"])["job_id"]
        for row in app.state.db.query("SELECT params FROM alerts WHERE kind = 'job_failed'")
    ]
    assert alerted
    assert cancelled_id not in alerted


@pytest.mark.timeout(600)
def test_the_vpn_down_state_in_the_ui(down_base_url):
    run_robot(
        down_base_url,
        Path(__file__).parent / "robot_down" / "09_vpn_down.robot",
        REPORTS / "vpn-down",
        REPORTS.parent / "junit-ui-vpn-down.xml",
    )
