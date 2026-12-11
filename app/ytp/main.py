"""The FastAPI application (issue #8): configuration, logging and /health.

The database (#9) is opened at startup; later issues add the qBittorrent and Jellyfin clients
(#10, #11) and the scheduler (#12). Everything with a lifetime is created in `create_app` / the
lifespan and hung off `app.state`, so tests build the app with explicit settings and nothing
is global.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, Response, status

from . import (
    __version__,
    accounts,
    api,
    auth,
    auth_api,
    jobs,
    spotify_api,
    subscriptions,
    youtube_cookies,
)
from .alerts import Alerter
from .auth import AuthMiddleware, LoginLimiter
from .backcatalog import TICK_SECONDS as BACKCATALOG_TICK_SECONDS
from .backcatalog import Backcatalog, BackcatalogManager
from .bodylimit import BodyLimitMiddleware
from .channel_images import LOOKUP_INTERVAL_SECONDS as CHANNEL_IMAGES_SECONDS
from .channel_images import ChannelImageService
from .channel_tiles import ChannelTiles, PlaylistTileLister
from .channel_videos import ChannelLister
from .channels import ChannelResolver
from .clients.jellyfin import JellyfinClient, LibraryRefresher
from .clients.qbittorrent import QbitClient
from .clients.watchdog import WatchdogStatusClient
from .config import Settings
from .db import Database, DatabaseError
from .direct_jobs import DirectWorker
from .feeds import FeedClient
from .jobs_api import TorrentProgress
from .logging_setup import configure_logging
from .logos import LogoService
from .mediathek_core import MediathekClient, MediathekRuns, Queuer
from .mediathek_poller import POLL_JOB_ID as MEDIATHEK_POLL_JOB_ID
from .mediathek_poller import MediathekPoller
from .mediathek_service import MediathekService
from .monitor import MONITOR_JOB_ID, MONITOR_SECONDS, AlertMonitor
from .netstatus import InternetChecker
from .notifier import NOTIFY_JOB_ID, NOTIFY_SECONDS, JobNotifier
from .organizer import FileOrganizer
from .playlist_poller import PlaylistPoller
from .playlist_runs import PlaylistRuns
from .playlist_sync import TICK_SECONDS as PLAYLIST_SYNC_SECONDS
from .playlist_sync import PlaylistSync
from .podcast_backlog import FEEDER_JOB_ID as BACKLOG_JOB_ID
from .podcast_backlog import FEEDER_SECONDS as BACKLOG_SECONDS
from .podcast_backlog import BacklogFeeder
from .podcast_jobs import POLL_JOB_ID as PODCAST_POLL_JOB_ID
from .podcast_jobs import PodcastPoller, PodcastWorker
from .podcast_tiles_api import FeedCache
from .podcasts import PodcastFeedClient
from .priority import PRIORITY_JOB_ID, PRIORITY_SECONDS, PriorityManager
from .reconciler import RECONCILE_JOB_ID, RECONCILE_SECONDS, Reconciler
from .safefetch import SafeFetcher
from .scheduler import AppScheduler
from .search import REGISTRY as SEARCH_REGISTRY
from .search import AdapterContext
from .search.adapters.youtube import search_with_ytdlp
from .search.service import SearchService
from .search.tmdb import TmdbResolver
from .server_defaults import ServerDefaults
from .spotify import SpotifyReader
from .spotify_import import SpotifyImporter
from .spotify_poller import SpotifyPoller
from .storage import StorageSampler
from .subscription_poller import POLL_JOB_ID, POLL_JOB_SECONDS, SubscriptionPoller
from .thumbs import ThumbCache, ThumbService
from .web import SecurityMiddleware, register_ui
from .youtube import YoutubeProbe
from .youtube_download import YoutubeDownloader
from .youtube_jobs import YoutubeWorker

logger = logging.getLogger(__name__)

# How long shutdown waits for the download workers before closing the database. Docker sends
# SIGTERM and compose gives 30 s (#113); 25 s leaves time for the rest of the shutdown.
WORKER_STOP_SECONDS = 25


@dataclass
class AppState:
    """Everything with a lifetime, declared once (issue #122).

    `create_app` sets what can exist before startup; the lifespan fills the rest. One field
    here replaces the same attribute being set to `None` in both places.
    """

    settings: Settings
    started_at: float
    db: Database | None = None
    db_error: str | None = None
    qbit: QbitClient | None = None
    torrent_progress: TorrentProgress | None = None
    scheduler: AppScheduler | None = None
    jellyfin: LibraryRefresher | None = None
    reconciler: Reconciler | None = None
    priority: PriorityManager | None = None
    defaults: ServerDefaults | None = None
    poller: SubscriptionPoller | None = None
    backcatalog: Backcatalog | None = None
    backcatalog_manager: BackcatalogManager | None = None
    podcast_feeds: PodcastFeedClient | None = None
    fetcher: SafeFetcher | None = None
    logos: LogoService | None = None
    channel_images: ChannelImageService | None = None
    thumbs: ThumbService | None = None
    search: SearchService | None = None
    podcast_worker: PodcastWorker | None = None
    podcast_poller: PodcastPoller | None = None
    mediathek_client: MediathekClient | None = None
    mediathek: MediathekService | None = None
    mediathek_poller: MediathekPoller | None = None
    backlog_feeder: BacklogFeeder | None = None
    monitor: AlertMonitor | None = None
    notifier: JobNotifier | None = None
    watchdog_status: WatchdogStatusClient | None = None
    internet: InternetChecker | None = None
    youtube: YoutubeProbe | None = None
    channels: ChannelResolver | None = None
    channel_tiles: ChannelTiles | None = None
    playlist_tiles: ChannelTiles | None = None  # the playlist popup's tiles (#156)
    playlist_runs: PlaylistRuns | None = None  # paced downloads of big playlists (#156)
    playlist_sync: PlaylistSync | None = None  # their collections and playlists in Jellyfin (#156)
    playlist_poller: PlaylistPoller | None = None  # new videos of subscribed playlists (#156)
    spotify: SpotifyImporter | None = None  # public Spotify playlists as music (#162)
    spotify_poller: SpotifyPoller | None = None  # new tracks of followed Spotify playlists (#162)
    feed_cache: FeedCache | None = None
    youtube_worker: YoutubeWorker | None = None
    youtube_worker_thread: threading.Thread | None = None
    podcast_worker_thread: threading.Thread | None = None
    direct_worker: DirectWorker | None = None
    direct_worker_thread: threading.Thread | None = None
    organizer: FileOrganizer | None = None
    storage: StorageSampler | None = None
    limiter: LoginLimiter | None = None
    test_account: accounts.Account | None = None
    trusted_proxies: auth.TrustedProxies | None = None
    worker_stop: threading.Event | None = None
    static_version: str = ""


@dataclass(frozen=True)
class WorkerRole:
    """One worker thread: its label, and the AppState attributes of the worker and its thread."""

    label: str
    worker: str
    thread: str


# /health and the shutdown iterate this one list, so they cannot fall out of step.
WORKERS = (
    WorkerRole("youtube", "youtube_worker", "youtube_worker_thread"),
    WorkerRole("podcasts", "podcast_worker", "podcast_worker_thread"),
    WorkerRole("direct", "direct_worker", "direct_worker_thread"),
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    state: AppState = app.state
    state.started_at = time.monotonic()  # /api/vpn says "starting" for a minute (#43)
    settings: Settings = state.settings
    configure_logging(settings.log_level)
    logger.info("starting", extra={"version": __version__, **settings.summary()})
    if not settings.jellyfin_configured:
        logger.warning("jellyfin is not configured: library refreshes are disabled")
    if settings.podcastindex_problems:
        # Names only, never a value: the source is listed as unavailable, the app starts (#136).
        logger.warning(
            "the Podcast Index credentials are not usable (set both, without spaces): "
            "the podcast search is unavailable",
            extra={"names": list(settings.podcastindex_problems)},
        )
    if settings.tmdb_read_token_problems:
        # Names only, never a value: the poster feature is off, the app starts normally (#145).
        logger.warning(
            "the TMDb read token is not usable (one value, no spaces): TMDb posters are off",
            extra={"names": list(settings.tmdb_read_token_problems)},
        )
    # The qBittorrent client does not touch the network until it is used (no login at startup:
    # the VPN may be down, and a failed login counts towards qBittorrent's ban).
    app.state.qbit = QbitClient.from_settings(settings) if settings.qbit_configured else None
    app.state.torrent_progress = TorrentProgress(app.state.qbit)
    if app.state.qbit is None:
        logger.warning("qbittorrent is not configured (QBIT_PASSWORD is empty): downloads disabled")
    app.state.watchdog_status = WatchdogStatusClient(settings.watchdog_status_url)
    app.state.youtube = YoutubeProbe(
        proxy=settings.ytdlp_proxy, timeout=settings.youtube_probe_timeout
    )
    app.state.channels = ChannelResolver(app.state.youtube)
    # Jellyfin: with no URL or key the refresher does nothing (the warning above says so).
    app.state.jellyfin = LibraryRefresher(
        JellyfinClient.from_settings(settings) if settings.jellyfin_configured else None
    )
    # Hardlinks finished downloads into the library (#16); the reconciler (#15) calls it.
    app.state.organizer = FileOrganizer(settings, app.state.jellyfin)
    # A database that cannot be opened must not hide behind a crash loop: the app stays up
    # "degraded", logs the reason and the fix, and /health answers 503 until it is restarted.
    # Reset per run: a second lifespan (a TestClient entered twice) must not keep the closed
    # database or the old error from the previous run when this open fails.
    state.db = None
    state.db_error = None
    try:
        app.state.db = Database.open(settings.database_path)
        logger.info("database ready", extra={"path": str(settings.database_path)})
    except DatabaseError as exc:
        app.state.db_error = str(exc)
        logger.error("database unavailable", extra={"error": str(exc), "hint": exc.hint})
    if app.state.db is not None:
        _set_up_accounts(app.state.db, settings, app.state.test_account)
    if app.state.db is not None and app.state.qbit is None:
        # Without qBittorrent no magnet can transfer. An old hold state from before must not
        # block the normal YouTube/podcast queues (#70); no priority manager will clear it.
        jobs.set_magnet_transferring(app.state.db, False)
    # The dashboard's storage sizes (#82): a background walk after downloads finish (debounced)
    # and once at start when nothing is cached yet. Never while the dashboard polls.
    state.storage = None
    if app.state.db is not None:
        app.state.storage = StorageSampler(app.state.db, settings)
        app.state.storage.start()
        app.state.storage.ensure_cached()
    # The one SafeFetcher (podcasts, search sources, .torrent files): public addresses only,
    # through the VPN proxy.
    fetcher = SafeFetcher(settings.podcast_proxy, blocked_networks=settings.fetch_blocked_networks)
    state.fetcher = fetcher
    state.podcast_feeds = PodcastFeedClient(fetcher)
    state.feed_cache = FeedCache()  # the episodes of the popup (#150)
    # Subscription logos (#133): a podcast logo takes the feed's egress (PODCAST_PROXY), a channel
    # logo the channel lookup's (YTDLP_PROXY). SafeFetcher speaks HTTP proxies only; with a
    # socks5 proxy configured for yt-dlp, channel logos are simply not fetched rather than sent
    # around the VPN.
    channel_proxy = settings.ytdlp_proxy
    channel_fetcher = (
        SafeFetcher(channel_proxy, blocked_networks=settings.fetch_blocked_networks)
        if not channel_proxy or channel_proxy.startswith("http://")
        else None
    )
    state.logos = LogoService(
        state.db,
        settings.logo_dir,
        channel_fetcher=channel_fetcher,
        podcast_fetcher=fetcher,
        resolver=state.channels,
    )
    if state.db is not None:
        # Remove pictures of subscriptions that a crash ended without their delete route
        # running (#133).
        await asyncio.to_thread(state.logos.prune_orphans)
        # Channel avatar and banner as folder.jpg / backdrop.jpg for Jellyfin (#148).
        if "youtube" in settings.library_dirs:
            state.channel_images = ChannelImageService(
                state.db,
                settings.library_path("youtube"),
                settings.library_dirs["youtube"],
                logos=state.logos,
                resolver=state.channels,
                refresher=state.jellyfin,
            )
    # The optional TMDb poster lookup (#145): constructed only with the owner's read token, so
    # without it the Pirate Bay source keeps its compact rows and no TMDb call is made.
    tmdb = TmdbResolver(settings.tmdb_read_token, fetcher) if settings.tmdb_configured else None
    # Public Spotify playlists as music (#162): read from Spotify's embed page, no login, no keys.
    state.spotify = SpotifyImporter(
        SpotifyReader(fetcher), search_with_ytdlp, proxy=settings.ytdlp_proxy
    )
    if tmdb is not None:  # a film in a series pack with no year in its name (#161)
        app.state.organizer.movie_lookup = tmdb.lookup_movie
    # The search page (#86): the sources are fixed in code (ytp.search.REGISTRY).
    state.search = SearchService(
        SEARCH_REGISTRY,
        settings,
        lambda: state.db,
        AdapterContext(settings=settings, fetcher=fetcher),
        # YouTube's thumbnails take the same egress as its search (YTDLP_PROXY); with a socks5
        # proxy SafeFetcher cannot be used, so that source simply has none (#135).
        thumb_sources=[
            entry.spec.name
            for entry in SEARCH_REGISTRY
            if entry.spec.name != "youtube" or channel_fetcher is not None
        ],
        thumb_providers=("tmdb",) if tmdb is not None else (),
    )
    state.thumbs = ThumbService(
        state.search,
        ThumbCache(settings.thumb_dir),
        default_fetcher=fetcher,
        fetchers={"youtube": channel_fetcher} if channel_fetcher is not None else {},
        resolvers={"tmdb": tmdb} if tmdb is not None else {},
    )
    # The first ten hits of every source are pre-warmed in the background (#142); the browser's
    # own requests are served first (ThumbService.prewarm).
    state.search.set_thumb_prewarm(state.thumbs.prewarm)
    await asyncio.to_thread(state.thumbs.sweep)
    logger.info("search sources", extra={"enabled": state.search.enabled_names()})
    # The workers and the scheduler are two groups; each starts and stops as a unit (#122).
    state.worker_stop = threading.Event()
    _start_workers(state, settings)
    _start_scheduler(state, settings)
    try:
        yield
    finally:
        _stop(state)


class WorkerThread(threading.Thread):
    """The thread of one download worker. It keeps the worker it runs: shutdown must wake THAT
    object, whatever `AppState.<worker>` points to by then (a test replaces it with a double, and
    the real worker would sit in its idle wait for five seconds; #143)."""

    def __init__(self, worker, stop: threading.Event, name: str):
        super().__init__(target=worker.run, args=(stop,), name=name, daemon=True)
        self.worker = worker


def _start_thread(worker, stop: threading.Event, name: str) -> WorkerThread:
    thread = WorkerThread(worker, stop, name)
    thread.start()
    return thread


def _start_workers(state: AppState, settings: Settings) -> None:
    """Create and start the three download workers (#18, #34, #91)."""
    if state.db is None:
        return
    stop = state.worker_stop
    assert stop is not None
    on_done = state.storage.request if state.storage is not None else None
    # YouTube downloads (#18): the database is the queue, one worker thread runs it.
    state.youtube_worker = YoutubeWorker(
        state.db,
        settings,
        YoutubeDownloader(
            proxy=settings.ytdlp_proxy,
            max_height=settings.youtube_max_height,
            # What an admin set as the server-wide default (#79) wins over the .env value.
            max_height_source=state.defaults.max_height,
            # SponsorBlock (#152): the server default (mark unless an admin chose otherwise).
            sponsorblock_source=state.defaults.sponsorblock_default,
            # The admin's YouTube login cookies, if one was stored (#46).
            cookie_file=youtube_cookies.cookie_path(settings),
        ),
        state.jellyfin,
        on_done=on_done,
        channel_images=state.channel_images,
    )
    state.youtube_worker_thread = _start_thread(state.youtube_worker, stop, "youtube")
    # Direct downloads from the search page (#91): the same kind of queue and worker thread.
    assert state.fetcher is not None
    assert state.search is not None
    search = state.search
    state.direct_worker = DirectWorker(
        state.db,
        settings,
        state.fetcher,
        state.jellyfin,
        host_allowed=lambda source, host: search.spec(source).allows_host(host),
        on_done=on_done,
    )
    state.direct_worker_thread = _start_thread(state.direct_worker, stop, "direct")
    # Podcast episodes (#34): the same kind of queue and worker thread.
    assert state.podcast_feeds is not None
    state.podcast_worker = PodcastWorker(
        state.db,
        settings,
        state.podcast_feeds,
        state.jellyfin,
        on_done=on_done,
    )
    state.podcast_worker_thread = _start_thread(state.podcast_worker, stop, "podcasts")


def _start_scheduler(state: AppState, settings: Settings) -> None:
    """Start the scheduler and everything that runs on it (#12, #15, #20, #34, #38, #45)."""
    if state.db is None:
        return
    state.scheduler = AppScheduler(state.db)
    state.scheduler.start()
    if state.qbit is not None:
        # Turns finished torrents into organized files (#15); the organizer arrives with #16.
        state.reconciler = Reconciler(
            state.db,
            state.qbit,
            state.organizer,
            on_organized=state.storage.request if state.storage is not None else None,
            stall_seconds=settings.magnet_stall_days * 86400,
            downloads_dir=settings.downloads_dir,
        )
        state.scheduler.add_interval_job(
            state.reconciler.run_once,
            job_id=RECONCILE_JOB_ID,
            seconds=RECONCILE_SECONDS,
            run_immediately=True,
        )
        # Holds normal torrents back while a high-priority job downloads (#51). The
        # watchdog status keeps a VPN/egress pause intact (the watchdog's policy wins).
        state.priority = PriorityManager(state.db, state.qbit, state.watchdog_status)
        state.scheduler.add_interval_job(
            state.priority.tick,
            job_id=PRIORITY_JOB_ID,
            seconds=PRIORITY_SECONDS,
            run_immediately=True,
        )
    lister = ChannelLister(state.youtube, cookie_file=youtube_cookies.cookie_path(settings))
    state.channel_tiles = ChannelTiles(lister)  # the popup's tiles (#150)
    state.playlist_tiles = ChannelTiles(PlaylistTileLister(lister))  # a playlist's (#156)
    # The poller also serves the "check now" button, so it exists even when the schedule is off.
    state.poller = SubscriptionPoller(
        state.db,
        FeedClient(settings.ytdlp_proxy),
        state.youtube_worker,
        poll_minutes=settings.subscription_poll_minutes or 60,
        defaults=state.defaults,
        probe=state.youtube,  # lives, premieres and Shorts are left out (#39)
        # The list of a channel's newest videos comes from yt-dlp (the RSS feed is the
        # fallback: YouTube answers it with 404 for whole networks), through the same proxy.
        lister=lister,
        logos=state.logos,
    )
    # Loading a channel's whole back catalogue, a few videos at a time (#137). The runs live in
    # the database; this job continues them after a restart.
    state.backcatalog = Backcatalog(
        state.db,
        lister,
        state.youtube_worker,
        default_height=state.defaults.max_height,
        disk_path=settings.downloads_dir,
        rate_limit=settings.backcatalog_rate_limit,
    )
    # Mediathek subscriptions (#154): programmes of the public broadcasters, new episodes filed as
    # series. The listing goes through the search source's token bucket (one request per second).
    assert state.search is not None
    assert state.direct_worker is not None
    state.mediathek_client = MediathekClient(state.search)
    queuer = Queuer(state.db, state.defaults.zone)
    state.mediathek = MediathekService(state.db, state.mediathek_client, queuer)
    # A big playlist is a paced run of the same machinery (#156).
    state.playlist_runs = PlaylistRuns(
        state.db,
        lister,
        default_height=state.defaults.max_height,
        disk_path=settings.downloads_dir,
        rate_limit=settings.backcatalog_rate_limit,
    )
    # What was downloaded from a playlist becomes a collection / shared playlist in Jellyfin (#156).
    state.playlist_sync = PlaylistSync(
        state.db,
        state.jellyfin.client if state.jellyfin is not None else None,
        state.playlist_runs,
        dict(settings.library_dirs),
        user_name=settings.jellyfin_playlist_user,
    )
    state.backcatalog_manager = BackcatalogManager(
        state.db,
        subscriptions.get,
        state.youtube_worker,
        disk_path=settings.downloads_dir,
        mediathek=MediathekRuns(state.db, queuer, state.direct_worker),
        playlists=state.playlist_runs,
    )
    state.scheduler.add_interval_job(
        state.backcatalog_manager.tick,
        job_id="backcatalog",
        seconds=BACKCATALOG_TICK_SECONDS,
    )
    state.scheduler.add_interval_job(
        state.playlist_sync.tick, job_id="playlist-sync", seconds=PLAYLIST_SYNC_SECONDS
    )
    if state.channel_images is not None:
        # One channel lookup per minute at most, never in a download's thread (#148).
        state.scheduler.add_interval_job(
            state.channel_images.tick, job_id="channel-images", seconds=CHANNEL_IMAGES_SECONDS
        )
    # New videos of subscribed channels go into the YouTube queue (#20). The feeds are
    # fetched through the same proxy as yt-dlp. The job always runs: which channels are due
    # is decided per subscription (#79), and an admin can switch polling on later.
    state.scheduler.add_interval_job(
        state.poller.run_once, job_id=POLL_JOB_ID, seconds=POLL_JOB_SECONDS
    )
    if settings.subscription_poll_minutes == 0:
        logger.info("channel polling is paused by default (SUBSCRIPTION_POLL_MINUTES=0)")
    # Podcast feeds, the same way (#34); slower, and the "check now" button works regardless.
    state.podcast_poller = PodcastPoller(
        state.db,
        state.podcast_feeds,
        state.podcast_worker,
        poll_minutes=settings.podcast_poll_minutes or 240,
        defaults=state.defaults,
        logos=state.logos,
    )
    # "All episodes" of a feed (#45): a few at a time into the queue, only while there is room.
    state.backlog_feeder = BacklogFeeder(state.db, state.podcast_worker, settings)
    state.scheduler.add_interval_job(
        state.backlog_feeder.tick, job_id=BACKLOG_JOB_ID, seconds=BACKLOG_SECONDS
    )
    state.scheduler.add_interval_job(
        state.podcast_poller.run_once,
        job_id=PODCAST_POLL_JOB_ID,
        seconds=POLL_JOB_SECONDS,
    )
    if settings.podcast_poll_minutes == 0:
        logger.info("podcast polling is paused by default (PODCAST_POLL_MINUTES=0)")
    # Mediathek programmes, the same way (#154): every few hours, "check now" works regardless.
    state.mediathek_poller = MediathekPoller(
        state.db,
        state.mediathek_client,
        state.direct_worker,
        queuer,
        poll_minutes=settings.mediathek_poll_minutes or 360,
        defaults=state.defaults,
    )
    state.scheduler.add_interval_job(
        state.mediathek_poller.run_once,
        job_id=MEDIATHEK_POLL_JOB_ID,
        seconds=POLL_JOB_SECONDS,
    )
    if settings.mediathek_poll_minutes == 0:
        logger.info("mediathek polling is paused by default (MEDIATHEK_POLL_MINUTES=0)")
    # Subscribed YouTube playlists (#156): new videos are loaded, "check now" works regardless; the
    # interval is the server's channel default.
    state.playlist_poller = PlaylistPoller(
        state.db,
        state.playlist_runs,
        state.youtube_worker,
        poll_minutes=settings.subscription_poll_minutes or 60,
        defaults=state.defaults,
    )
    state.scheduler.add_interval_job(
        state.playlist_poller.run_once, job_id="playlist-poll", seconds=POLL_JOB_SECONDS
    )
    # Followed Spotify playlists (#162): their new tracks, once a day.
    if state.spotify is not None:
        state.spotify_poller = SpotifyPoller(
            state.db,
            state.playlist_runs,
            state.youtube_worker,
            state.spotify,
            settings.library_path("music"),
            poll_minutes=24 * 60,
            defaults=state.defaults,
        )
        state.scheduler.add_interval_job(
            state.spotify_poller.run_once, job_id="spotify-poll", seconds=POLL_JOB_SECONDS
        )
    # Notices what a person should know about and writes the alert log (#38).
    state.monitor = AlertMonitor(state.db, state.watchdog_status, settings.data_root)
    state.scheduler.add_interval_job(
        state.monitor.run_once,
        job_id=MONITOR_JOB_ID,
        seconds=MONITOR_SECONDS,
    )
    # Push messages for finished and failed downloads (#153): off without NOTIFY_URL.
    state.notifier = JobNotifier(
        state.db,
        _notify_sender(settings),
        link_base=settings.notify_link_base,
        language=settings.notify_language,
    )
    state.scheduler.add_interval_job(
        state.notifier.run_once, job_id=NOTIFY_JOB_ID, seconds=NOTIFY_SECONDS
    )
    if state.jellyfin is not None and state.jellyfin.enabled:
        # Sends the debounced library refresh once things have been quiet for a while.
        state.scheduler.add_interval_job(
            state.jellyfin.flush_due, job_id="jellyfin-refresh", seconds=5
        )


def _notify_sender(settings: Settings) -> Alerter | None:
    """The sender of the push messages (#153): the watchdog's `Alerter` with its own name, ntfy
    format, and ONE retry after ten seconds (a dead server must not pile messages up)."""
    if not settings.notify_url:
        return None
    return Alerter(
        settings.notify_url,
        settings.notify_token,
        "ntfy",
        user_agent="youtube-premium-app",
        retry_pauses=(10.0,),
    )


def _stop(state: AppState) -> None:
    """Stop the workers, the pollers, the scheduler, the storage sampler and the database."""
    if state.worker_stop is not None:
        state.worker_stop.set()
    # Stop the running downloads through their own CancelToken (reason SHUTDOWN, #128), and
    # wake idle workers: otherwise each would sit in its idle wait for up to five seconds.
    # `run_one` returns an interrupted job to `queued`, not `cancelled` (#117).
    # The worker a thread RUNS is the one to stop; the attribute of the app state is stopped too
    # when it is another object (a test double), so nothing waits for its idle timeout (#143).
    workers = [(role, getattr(state, role.worker), getattr(state, role.thread)) for role in WORKERS]
    for _role, worker, thread in workers:
        running = getattr(thread, "worker", None)
        for each in {id(w): w for w in (running, worker) if w is not None}.values():
            stop_all = getattr(each, "stop_all", None)
            if stop_all is not None:
                stop_all()
            else:  # a test double without the cancel machinery: at least wake it
                each.wake()
    deadline = time.monotonic() + WORKER_STOP_SECONDS
    for _role, worker, thread in workers:
        if thread is None:
            continue
        thread.join(max(0.0, deadline - time.monotonic()))
        if thread.is_alive():
            logger.warning(
                "worker thread still running at shutdown",
                extra={"worker": worker.label if worker is not None else "?"},
            )
    if state.thumbs is not None:
        state.thumbs.close()
    if state.poller is not None:
        state.poller.stop.set()  # a run in progress ends after its current channel
    if state.podcast_poller is not None:
        state.podcast_poller.stop.set()
    if state.mediathek_poller is not None:
        state.mediathek_poller.stop.set()
    if state.scheduler is not None:
        state.scheduler.shutdown()
    if state.notifier is not None and state.notifier.alerter is not None:
        state.notifier.alerter.close()  # deliver what is queued, then stop its thread
    if state.storage is not None:
        state.storage.stop()
    if state.db is not None:
        state.db.close()
    logger.info("stopped")


def _set_up_accounts(
    db: Database, settings: Settings, test_account: accounts.Account | None = None
) -> None:
    """The first admin from `.env` (see `accounts.bootstrap_admin`), or a warning if there is no
    account at all (nobody could log in). `test_account` is the test hook (#76)."""
    if test_account is not None:  # tests only: the account every request counts as
        with db.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO accounts (id, username, password_hash, role) "
                "VALUES (?, ?, 'test', ?)",
                (test_account.id, test_account.username, test_account.role),
            )
    if settings.admin_password_hash:
        result = accounts.bootstrap_admin(db, settings.admin_user, settings.admin_password_hash)
        logger.info("admin account", extra={"result": result, "admin_user": settings.admin_user})
    elif not accounts.any_exists(db):
        logger.error(
            "no account exists, so nobody can log in: set the admin password with "
            "`make admin-password` (it writes APP_ADMIN_USER and APP_ADMIN_PASSWORD_HASH to .env), "
            "then restart the app"
        )


def _workers_state(state: AppState) -> str:
    """Whether the download worker threads are alive (for /health, #69).

    A worker whose thread died would leave the API accepting jobs (201) that nobody ever runs;
    the app must say so instead of looking healthy.
    """
    workers = [
        (role.label, getattr(state, role.worker), getattr(state, role.thread)) for role in WORKERS
    ]
    dead = [
        name
        for name, worker, thread in workers
        if worker is not None and (thread is None or not thread.is_alive())
    ]
    if dead:
        return "not running: " + ", ".join(dead)
    if all(worker is None for _, worker, _ in workers):
        return "disabled: no database"
    return "ok"


def create_app(
    settings: Settings | None = None, *, test_account: accounts.Account | None = None
) -> FastAPI:
    """Build the app. With no argument the settings come from the environment.

    `test_account` is the test hook (#76): when given, every request counts as that account and
    its row is put into the database. Only tests pass it; `python -m ytp` never does.
    """
    resolved = settings if settings is not None else Settings.from_env()
    # No /docs, /redoc or /openapi.json: nothing needs them and the app is LAN-only anyway.
    app = FastAPI(
        title="youtube-premium",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state = AppState(
        settings=resolved,
        started_at=time.monotonic(),
        torrent_progress=TorrentProgress(None),
        jellyfin=LibraryRefresher(None),
        defaults=ServerDefaults(lambda: app.state.db, resolved),
        internet=InternetChecker(  # independent of the watchdog (#63)
            resolved.internet_check_host, resolved.internet_check_port
        ),
        limiter=LoginLimiter(),
        test_account=test_account,  # tests only (#76)
        trusted_proxies=auth.TrustedProxies(resolved.trusted_proxy),
    )
    api.register(app)
    spotify_api.register(app)
    auth_api.register(app)
    register_ui(app)
    # The last middleware added is the outermost: the same-origin check and the security headers
    # see every request first, the login check (#44) runs inside them.
    app.add_middleware(
        AuthMiddleware,
        routes=lambda: app.routes,
        database=lambda: app.state.db,
        test_account=lambda: app.state.test_account,
    )
    # Inside the security middleware (its headers are on a 413 too, and a cross-site POST is
    # refused before anything is read), outside the login check (an unauthenticated body is
    # limited as well).
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(SecurityMiddleware)

    @app.get("/health")
    async def health(response: Response) -> dict[str, object]:
        """Is the app itself fine? Deliberately does not call qBittorrent or Jellyfin.

        Both sit behind the VPN or depend on it; a check that reached for them would go red
        every time the tunnel reconnects and say nothing about this service (the VPN has its
        own watchdog, #18/#22). A degraded app answers 503, so Docker's HEALTHCHECK sees it.
        """
        data_root_ok = resolved.data_root.is_dir()
        db: Database | None = app.state.db
        if db is None:
            db_state = f"unavailable: {app.state.db_error or 'not opened'}"
        else:
            # The health check must answer even while a write transaction holds the database
            # lock; both checks are short but they are database calls (#116).
            problem = await asyncio.to_thread(db.check)
            db_state = "ok" if problem is None else f"unavailable: {problem}"
        scheduler: AppScheduler | None = app.state.scheduler
        if scheduler is None:
            scheduler_state = "disabled: no database"
        else:
            scheduler_problem = await asyncio.to_thread(scheduler.check)
            scheduler_state = "ok" if scheduler_problem is None else f"stalled: {scheduler_problem}"
        workers_state = _workers_state(app.state)
        # "disabled" is already reported through the database; only a scheduler or a worker
        # that should work and does not turns the app unhealthy on its own (#69).
        healthy = (
            data_root_ok and db_state == "ok" and scheduler_state == "ok" and workers_state == "ok"
        )
        if not healthy:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "ok" if healthy else "degraded",
            "version": __version__,
            "checks": {
                "data_root": "ok" if data_root_ok else "missing",
                "database": db_state,
                "scheduler": scheduler_state,
                "workers": workers_state,
            },
        }

    return app
