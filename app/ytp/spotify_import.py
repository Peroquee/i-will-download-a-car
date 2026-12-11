"""A Spotify playlist as music jobs (issue #162).

The page drives it in three steps, each a short request:

1. **`load(playlist_id)`**: read the playlist (`ytp.spotify`) and keep it for `TTL` seconds, so the
   next steps work on what the SERVER read, never on names the page sends.
2. **`match(playlist_id, track_ids)`**: a few tracks at a time (the page shows the progress): the
   album from Spotify's track page, then a YouTube search (`ytsearch10:`, flat, the same yt-dlp
   options as the search source) and `ytp.spotify_match`. No confident match is "not found".
3. **`chosen(playlist_id, track_ids)`**: the matched tracks the person wants, as
   `Queued(track, match)`; `spotify_api` turns them into ordinary `music` jobs (audio only).

Names: the artist is the artist of the YouTube "- Topic" channel when the match is one (the same
folder #156 files a YouTube Music playlist under), else the track's first Spotify artist; the
album is Spotify's, else `Singles` (and then YouTube's own album name where it has one, as for a
YouTube playlist); the title is Spotify's.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from . import spotify_match
from .metadata import sanitize_name
from .playlists import SINGLES, artist_of
from .spotify import SpotifyPlaylist, SpotifyReader, SpotifyTrack
from .spotify_match import Candidate, Track
from .youtube import VIDEO_ID, ProbeError

logger = logging.getLogger(__name__)

TTL = 15 * 60.0  # how long a read playlist and its matches are kept
MAX_KEPT = 20
SEARCH_RESULTS = 10
MAX_CHUNK = 10  # tracks per `match` call
SEARCH_SLOTS = 2  # YouTube searches at the same time

Search = Callable[[str, dict[str, Any], int], list[dict[str, Any]]]


class Expired(Exception):
    """The playlist is not in memory any more (or never was): load it again."""


@dataclass(frozen=True)
class TrackMatch:
    track_id: str
    album: str  # "" = unknown
    video: Candidate | None  # None = not found
    topic: bool = False  # the video is on the artist's "- Topic" channel
    error: str = ""  # "search": YouTube could not be asked (the track may still be found later)


@dataclass(frozen=True)
class Queued:
    track: SpotifyTrack
    match: TrackMatch
    position: int = 0  # the track's place in the playlist

    @property
    def artist(self) -> str:
        if self.match.topic and self.match.video is not None:
            return artist_of(self.match.video.channel)
        return self.track.artists[0] if self.track.artists else "Unknown artist"

    @property
    def album(self) -> str:
        return self.match.album or SINGLES


@dataclass
class _Entry:
    playlist: SpotifyPlaylist
    at: float
    matches: dict[str, TrackMatch]


def job_payload(item: Queued, sponsorblock: str | None) -> dict[str, Any]:
    """What a music job of this track is: the names are Spotify's (a paced run stores this)."""
    assert item.match.video is not None
    data: dict[str, Any] = {
        "channel": sanitize_name(item.artist, "Unknown artist"),
        "title": sanitize_name(item.track.title, item.match.video.video_id),
        "target": "music",
        "audio_only": True,
        "album": sanitize_name(item.album, "Singles"),
        "playlist_position": item.position,
    }
    if sponsorblock is not None:
        data["sponsorblock"] = sponsorblock
    return data


def candidates_from(entries: list[dict[str, Any]]) -> list[Candidate]:
    """Search hits (yt-dlp flat entries) as candidates; a live stream, a premiere or anything
    without a proper id is dropped."""
    found = []
    for entry in entries:
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id):
            continue
        if entry.get("live_status") in ("is_live", "is_upcoming", "post_live"):
            continue
        duration = entry.get("duration")
        title = entry.get("title")
        channel = entry.get("channel") or entry.get("uploader") or ""
        found.append(
            Candidate(
                video_id,
                title if isinstance(title, str) else "",
                channel if isinstance(channel, str) else "",
                float(duration)
                if isinstance(duration, (int, float)) and not isinstance(duration, bool)
                else None,
            )
        )
    return found


def _is_topic(candidate: Candidate, track: Track) -> bool:
    return spotify_match.artist_channel(candidate, track.artists)[0]


class SpotifyImporter:
    def __init__(
        self,
        reader: SpotifyReader,
        search: Search,
        *,
        proxy: str = "",
        tolerance: float = spotify_match.DEFAULT_TOLERANCE,
        clock: Callable[[], float] = time.monotonic,
        socket_timeout: float = 10.0,
    ):
        self._reader = reader
        self._search = search
        self._proxy = proxy
        self._tolerance = tolerance
        self._clock = clock
        self._socket_timeout = socket_timeout
        self._kept: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(SEARCH_SLOTS)

    # ------------------------------------------------------------------ 1. the playlist

    def read(self, playlist_id: str) -> SpotifyPlaylist:
        """The playlist as Spotify shows it now, kept nowhere (the nightly poll)."""
        return self._reader.playlist(playlist_id)

    def match_track(self, track: SpotifyTrack) -> TrackMatch:
        """The match of one track, asked afresh (the nightly poll)."""
        return self._match_one(track)

    def load(self, playlist_id: str) -> SpotifyPlaylist:
        playlist = self._reader.playlist(playlist_id)
        with self._lock:
            self._kept[playlist_id] = _Entry(playlist, self._clock(), {})
            self._kept.move_to_end(playlist_id)
            while len(self._kept) > MAX_KEPT:
                self._kept.popitem(last=False)
        return playlist

    def _entry(self, playlist_id: str) -> _Entry:
        with self._lock:
            entry = self._kept.get(playlist_id)
            if entry is None or self._clock() - entry.at > TTL:
                self._kept.pop(playlist_id, None)
                raise Expired
            return entry

    def kept(self, playlist_id: str) -> SpotifyPlaylist:
        """The playlist as `load` read it (for the subscription). Raises Expired."""
        return self._entry(playlist_id).playlist

    # ------------------------------------------------------------------ 2. the matches

    def match(self, playlist_id: str, track_ids: list[str]) -> list[TrackMatch]:
        entry = self._entry(playlist_id)
        by_id = {t.track_id: t for t in entry.playlist.tracks}
        out = []
        for track_id in track_ids[:MAX_CHUNK]:
            track = by_id.get(track_id)
            if track is None:
                continue
            found = entry.matches.get(track_id)
            if found is None or found.error:
                found = self._match_one(track)
                with self._lock:
                    entry.matches[track_id] = found
            out.append(found)
        return out

    def _match_one(self, track: SpotifyTrack) -> TrackMatch:
        album = self._reader.album(track.track_id)
        wanted = Track(track.artists, track.title, album, track.duration)
        if not track.artists or track.duration is None:
            return TrackMatch(track.track_id, album, None)
        queries = (
            spotify_match.query_for(wanted),
            f"{track.artists[0]} - {track.title} (Audio)",
        )
        failed = False
        for query in queries:
            try:
                hits = candidates_from(self._ask(query))
            except ProbeError:
                failed = True
                continue
            except Exception:  # yt-dlp or the network: the track stays open, never the whole call
                logger.warning("spotify: youtube search failed", exc_info=True)
                failed = True
                continue
            chosen = spotify_match.best_match(wanted, hits, self._tolerance)
            if chosen is not None:
                return TrackMatch(track.track_id, album, chosen, _is_topic(chosen, wanted))
        return TrackMatch(track.track_id, album, None, error="search" if failed else "")

    def _ask(self, query: str) -> list[dict[str, Any]]:
        from .search.adapters.youtube import search_options

        options = search_options(self._proxy, self._socket_timeout)
        with self._slots:
            return self._search(f"ytsearch{SEARCH_RESULTS}:{query}", options, SEARCH_RESULTS)

    # ------------------------------------------------------------------ 3. what is queued

    def chosen(
        self, playlist_id: str, track_ids: list[str] | None
    ) -> tuple[SpotifyPlaylist, list[Queued]]:
        """The matched tracks of the playlist in its order (all, or only `track_ids`)."""
        entry = self._entry(playlist_id)
        wanted = None if track_ids is None else set(track_ids)
        queued = []
        for position, track in enumerate(entry.playlist.tracks):
            found = entry.matches.get(track.track_id)
            if found is None or found.video is None:
                continue
            if wanted is None or track.track_id in wanted:
                queued.append(Queued(track, found, position))
        return entry.playlist, queued
