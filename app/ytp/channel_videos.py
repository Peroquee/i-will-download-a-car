"""The newest uploads of a channel, listed with yt-dlp (instead of the RSS feed).

YouTube's RSS feed (`feeds/videos.xml?channel_id=...`) answers 404 for whole IP ranges and at
times for everybody (from about 2026-11-04 for all of this installation's channels, and public
reports since December 2025). The poller therefore asks yt-dlp first, with the **flat** listing of
the channel's Videos tab: one request, the 30 newest entries, no extraction of the single videos
(that happens only for videos that are new, to apply the live/premiere/Short rules of #39). The
tab lists neither Shorts nor live streams. Same proxy, same restricted yt-dlp (YouTube
extractors only, no config, no cache) as every other lookup (youtube.py).

What the list does NOT have is a publication date for each entry. The poller copes with that
(subscription_poller.py: it walks from the newest video and only dates the ones it does not know).

Everything yt-dlp is given is rebuilt from the channel id; failures become `ProbeError` with a
stable `kind` (`not_found` = the channel does not exist any more, `bot_check`, `network`,
`timeout`, `busy`, `unknown`).
"""

from __future__ import annotations

import itertools
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import youtube_cookies
from .feeds import VIDEO_ID, FeedEntry
from .playlists import LIST_ID
from .video_filter import VideoTraits, tile_skip_reason
from .youtube import ProbeError, YoutubeProbe, _clean, classify, ydl_options

logger = logging.getLogger(__name__)

LIMIT = 30
MAX_CATALOGUE = 5000  # the most videos of one channel a back-catalogue run takes (#137)
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
PLAYLIST_ID = LIST_ID  # one pattern for everything that reaches yt-dlp (#156)
PLAYLIST_EXTRACTORS = ("youtube", "youtube:tab")  # a playlist is a "youtube:tab" page
_PLACEHOLDER = re.compile(r"\[(private|deleted) video\]", re.IGNORECASE)
_UNAVAILABLE = frozenset({"private", "needs_auth", "subscriber_only"})
TABS = ("videos", "streams")  # the tabs the tile popup lists (#150); Shorts are never asked for
_NO_TAB = re.compile(r"does not have a (videos|streams) tab", re.IGNORECASE)
_GONE = re.compile(
    r"channel (does not exist|is not available|was terminated|has been terminated)|"
    r"this account has been terminated|http error 404|404: not found",
    re.IGNORECASE,
)


def _list_with_ytdlp(url: str, options: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    """The first `limit` flat entries of a channel tab. The entries come lazily page by page, so
    they are cut off here: asking for them all would walk through the whole channel."""
    import yt_dlp  # imported late: only needed when a listing really runs

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False, process=False)
            entries = info.get("entries") if isinstance(info, dict) else None
            if entries is None:
                raise ProbeError("unknown", "YouTube returned no video list for this channel.")
            return [e for e in itertools.islice(entries, limit) if isinstance(e, dict)]
    except yt_dlp.utils.DownloadError as exc:
        text = str(exc)
        if _NO_TAB.search(text):
            raise ProbeError("no_tab", "This channel has no such tab.") from exc
        if _GONE.search(text):
            raise ProbeError(
                "not_found", "YouTube says this channel does not exist any more."
            ) from exc
        raise classify(text) from exc


_PLAYLIST_PRIVATE = re.compile(
    r"playlist is private|private playlist|sign in to view this playlist|"
    r"playlist.{0,40}requires? (a )?(login|sign)",
    re.IGNORECASE,
)
_PLAYLIST_UNVIEWABLE = re.compile(r"playlist type is unviewable", re.IGNORECASE)
_PLAYLIST_GONE = re.compile(
    r"playlist (does not exist|is not available|is unavailable|was deleted)|"
    r"http error 404|404: not found",
    re.IGNORECASE,
)


def _list_playlist_with_ytdlp(
    url: str, options: dict[str, Any], limit: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the playlist's own fields, its first `limit` flat entries in the playlist's order). The
    entries are read lazily page by page and cut here, like a channel's."""
    import yt_dlp  # imported late: only needed when a listing really runs

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False, process=False)
            entries = info.get("entries") if isinstance(info, dict) else None
            if entries is None:
                raise ProbeError("unknown", "YouTube returned no video list for this playlist.")
            head = {k: v for k, v in info.items() if k != "entries"}
            return head, [e for e in itertools.islice(entries, limit) if isinstance(e, dict)]
    except yt_dlp.utils.DownloadError as exc:
        text = str(exc)
        if _PLAYLIST_PRIVATE.search(text):
            raise ProbeError(
                "private", "This playlist is private: only public and unlisted playlists work."
            ) from exc
        if _PLAYLIST_UNVIEWABLE.search(text):
            raise ProbeError(
                "unsupported", "YouTube does not let this kind of list be opened as a playlist."
            ) from exc
        if _PLAYLIST_GONE.search(text):
            raise ProbeError(
                "not_found",
                "YouTube says this playlist does not exist (a private one looks the same: "
                "only public and unlisted playlists work).",
            ) from exc
        raise classify(text) from exc


@dataclass(frozen=True)
class TileEntry:
    """One tile of the channel popup (#150): what the flat listing says. `timestamp` is YouTube's
    own "3 weeks ago" turned into a moment by yt-dlp (`approximate_date`): coarse, never exact."""

    video_id: str
    title: str
    duration: int  # seconds; 0 = the listing does not say
    views: int | None
    timestamp: int | None  # approximate, seconds since the epoch
    finished_stream: bool
    channel: str = ""  # the video's own channel: a playlist mixes channels (#156)


@dataclass(frozen=True)
class TileListing:
    """The tiles of one tab: `tiles` after the Shorts / running / upcoming rules, `raw` how many
    entries yt-dlp gave (before them), `complete` when the tab has no more, `available` False when
    the channel has no such tab (a channel without live streams has no Streams tab)."""

    tiles: list[TileEntry]
    raw: int
    complete: bool
    available: bool = True
    title: str = ""  # a playlist's own title and owner (#156); empty for a channel tab
    owner: str = ""


@dataclass(frozen=True)
class CatalogueEntry:
    """One video of a channel's whole list (#137): what the flat listing says, nothing more."""

    video_id: str
    title: str
    duration: int  # seconds; 0 = the listing does not say
    traits: VideoTraits  # for `video_filter.skip_reason`


@dataclass(frozen=True)
class PlaylistEntry:
    """One video of a playlist (#156): what the flat listing says, in the playlist's order. Unlike a
    channel's list the entries have different channels, so each carries its own."""

    video_id: str
    title: str
    channel: str
    duration: int  # seconds; 0 = the listing does not say
    views: int | None
    timestamp: int | None
    traits: VideoTraits  # for `video_filter.tile_skip_reason`


@dataclass(frozen=True)
class PlaylistListing:
    """The first entries of a playlist: its title and owner, the usable `entries` (valid and
    distinct ids, no deleted or private placeholders), `raw` how many entries yt-dlp gave, and
    `complete` when there were fewer than asked for."""

    title: str
    owner: str
    entries: list[PlaylistEntry]
    raw: int
    complete: bool


class ChannelLister:
    """`list(channel_id)`: the newest videos of a channel, newest first, as `FeedEntry`s without a
    date. Never raises anything but ProbeError."""

    def __init__(
        self,
        probe: YoutubeProbe,
        *,
        limit: int = LIMIT,
        max_parallel: int = 2,
        extract: Callable[[str, dict[str, Any], int], list[dict[str, Any]]] | None = None,
        cookie_file: Path | None = None,
        extract_playlist: Callable[
            [str, dict[str, Any], int], tuple[dict[str, Any], list[dict[str, Any]]]
        ]
        | None = None,
    ):
        self._probe = probe
        self.limit = limit
        self._extract = extract  # None: yt-dlp (looked up when used, so a test can replace it)
        self._extract_playlist = extract_playlist  # the same for a playlist (#156)
        self._slots = threading.BoundedSemaphore(max_parallel)
        self._cookie_file = cookie_file  # the admin's YouTube login cookies (#46)

    def __repr__(self) -> str:
        return f"ChannelLister(limit={self.limit})"

    def _flat(
        self, channel_id: str, limit: int, tab: str = "videos", dates: bool = False
    ) -> list[dict[str, Any]]:
        """The first `limit` raw entries of one tab of the channel (the Videos tab by default).
        `dates` asks yt-dlp to turn YouTube's "3 weeks ago" into an approximate `timestamp`."""
        if tab not in TABS:
            raise ProbeError("unsupported", "not a channel tab")
        if not CHANNEL_ID.fullmatch(channel_id):
            raise ProbeError("unsupported", "not a channel id")
        # Every listing gets its own throwaway cookie copy: yt-dlp truncates and rewrites the
        # cookiefile in place, and up to two listings run at the same time (#46 follow-up).
        # The slot is taken first, so no copy waits around for a free one.
        with self._slots, youtube_cookies.private_copy(self._cookie_file) as cookie_copy:
            options = ydl_options(self._probe.proxy, self._probe.socket_timeout, cookie_copy)
            options |= {
                "extract_flat": "in_playlist",
                "noplaylist": False,
                "allowed_extractors": ["youtube", "youtube:tab"],  # channel tabs are "youtube:tab"
            }
            if dates:
                options["extractor_args"] = {"youtubetab": {"approximate_date": [""]}}
            url = f"https://www.youtube.com/channel/{channel_id}/{tab}"
            try:
                return (self._extract or _list_with_ytdlp)(url, options, limit)
            except ProbeError:
                raise
            except Exception as exc:  # a bug or an odd failure in yt-dlp must not stop the poll
                logger.exception("yt-dlp channel listing crashed")
                raise ProbeError("unknown", f"the listing failed: {type(exc).__name__}") from exc

    def list(self, channel_id: str) -> list[FeedEntry]:
        entries = []
        for item in self._flat(channel_id, self.limit):
            video_id = item.get("id") if isinstance(item, dict) else None
            if isinstance(video_id, str) and VIDEO_ID.fullmatch(video_id):
                entries.append(FeedEntry(video_id, _clean(item.get("title")), None))
        return entries

    def list_catalogue(self, channel_id: str, limit: int = MAX_CATALOGUE) -> list[CatalogueEntry]:
        """Every video of the channel (up to `limit`), newest first, for a back-catalogue run
        (#137): the same single flat listing as `list`, only not cut at 30. Nothing is
        downloaded and no video is looked at one by one. Raises ProbeError like `list`."""
        entries = []
        seen = set()
        for item in self._flat(channel_id, limit):
            video_id = item.get("id") if isinstance(item, dict) else None
            if not (isinstance(video_id, str) and VIDEO_ID.fullmatch(video_id)):
                continue
            if video_id in seen:
                continue
            seen.add(video_id)
            traits = VideoTraits.from_info(
                {
                    "live_status": item.get("live_status"),
                    "media_type": item.get("media_type"),
                    "duration": item.get("duration"),
                    "webpage_url": item.get("url") or item.get("webpage_url"),
                    "is_live": item.get("is_live"),
                    "was_live": item.get("was_live"),
                }
            )
            entries.append(
                CatalogueEntry(video_id, _clean(item.get("title")), traits.duration, traits)
            )
        return entries

    def list_tiles(self, channel_id: str, tab: str, limit: int) -> TileListing:
        """The first `limit` entries of the Videos or Streams tab as tiles, newest first, with
        approximate dates (#150). Shorts, running or upcoming streams and premieres are left out; a
        finished live stream stays. No request per video: one flat listing, the same restricted
        yt-dlp, proxy and slots as every other lookup. Raises ProbeError like `list`; a channel
        without the tab gives `available=False` instead."""
        try:
            raw = self._flat(channel_id, limit, tab, dates=True)
        except ProbeError as error:
            if error.kind == "no_tab":
                return TileListing([], 0, True, available=False)
            raise
        tiles: list[TileEntry] = []
        seen: set[str] = set()
        for item in raw:
            video_id = item.get("id") if isinstance(item, dict) else None
            if not (isinstance(video_id, str) and VIDEO_ID.fullmatch(video_id)) or video_id in seen:
                continue
            seen.add(video_id)
            traits = VideoTraits.from_info(
                {
                    "live_status": item.get("live_status"),
                    "media_type": item.get("media_type"),
                    "duration": item.get("duration"),
                    "webpage_url": item.get("url") or item.get("webpage_url"),
                    "is_live": item.get("is_live"),
                    "was_live": item.get("was_live"),
                }
            )
            if tile_skip_reason(traits) is not None:
                continue
            views = item.get("view_count")
            stamp = item.get("timestamp")
            tiles.append(
                TileEntry(
                    video_id,
                    _clean(item.get("title")),
                    traits.duration,
                    views
                    if isinstance(views, int) and not isinstance(views, bool) and views >= 0
                    else None,
                    int(stamp)
                    if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and stamp > 0
                    else None,
                    traits.was_live or traits.live_status == "was_live",
                )
            )
        return TileListing(tiles, len(raw), len(raw) < limit)

    # ------------------------------------------------------------------ playlists (#156)

    def list_playlist(self, playlist_id: str, limit: int) -> PlaylistListing:
        """The first `limit` entries of a public or unlisted playlist, in its order, with the same
        restricted yt-dlp, proxy, cookie copy and slots as every other listing. Placeholders for
        deleted and private videos are left out, the rest of the entries are not judged here
        (`list_playlist_tiles` and a run apply the Short and live rules). Raises ProbeError like
        `list` (`private`, `not_found`, `bot_check`, `network`, ...)."""
        if not PLAYLIST_ID.fullmatch(playlist_id):
            raise ProbeError("unsupported", "not a playlist id")
        with self._slots, youtube_cookies.private_copy(self._cookie_file) as cookie_copy:
            options = ydl_options(self._probe.proxy, self._probe.socket_timeout, cookie_copy)
            options |= {
                "extract_flat": "in_playlist",
                "noplaylist": False,
                "allowed_extractors": list(PLAYLIST_EXTRACTORS),
                "extractor_args": {"youtubetab": {"approximate_date": [""]}},
            }
            url = f"https://www.youtube.com/playlist?list={playlist_id}"
            try:
                head, raw = (self._extract_playlist or _list_playlist_with_ytdlp)(
                    url, options, limit
                )
            except ProbeError:
                raise
            except Exception as exc:  # a bug or an odd failure in yt-dlp must not become a 500
                logger.exception("yt-dlp playlist listing crashed")
                raise ProbeError("unknown", f"the listing failed: {type(exc).__name__}") from exc
        entries: list[PlaylistEntry] = []
        seen: set[str] = set()
        for item in raw:
            video_id = item.get("id") if isinstance(item, dict) else None
            if not (isinstance(video_id, str) and VIDEO_ID.fullmatch(video_id)) or video_id in seen:
                continue
            title = _clean(item.get("title"))
            if _PLACEHOLDER.fullmatch(title) or item.get("availability") in _UNAVAILABLE:
                continue
            seen.add(video_id)
            views = item.get("view_count")
            stamp = item.get("timestamp")
            traits = VideoTraits.from_info(
                {
                    "live_status": item.get("live_status"),
                    "media_type": item.get("media_type"),
                    "duration": item.get("duration"),
                    "webpage_url": item.get("url") or item.get("webpage_url"),
                    "is_live": item.get("is_live"),
                    "was_live": item.get("was_live"),
                }
            )
            entries.append(
                PlaylistEntry(
                    video_id,
                    title,
                    _clean(item.get("channel") or item.get("uploader")),
                    traits.duration,
                    views
                    if isinstance(views, int) and not isinstance(views, bool) and views >= 0
                    else None,
                    int(stamp)
                    if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and stamp > 0
                    else None,
                    traits,
                )
            )
        return PlaylistListing(
            _clean(head.get("title")),
            _clean(head.get("channel") or head.get("uploader")),
            entries,
            len(raw),
            len(raw) < limit,
        )

    def list_playlist_tiles(self, playlist_id: str, limit: int) -> TileListing:
        """The first `limit` entries of a playlist as tiles, **in the playlist's order** and
        without Shorts (always, #156), running streams and premieres. A finished live stream
        stays, as in a channel's popup."""
        listing = self.list_playlist(playlist_id, limit)
        tiles = [
            TileEntry(
                e.video_id,
                e.title,
                e.duration,
                e.views,
                e.timestamp,
                e.traits.was_live or e.traits.live_status == "was_live",
                e.channel,
            )
            for e in listing.entries
            if tile_skip_reason(e.traits) is None
        ]
        return TileListing(
            tiles, listing.raw, listing.complete, True, listing.title, listing.owner
        )
