"""A big playlist download, paced (issue #156).

A playlist of up to `PACED_FROM - 1` videos is downloaded like any selection: the page sends one
ordinary `POST /api/youtube/download` per video. From `PACED_FROM` videos on, hundreds of jobs at
once would swamp the queue and the home connection, so the page asks for a **run** instead: the
same machinery as a channel's back catalogue (#137, `ytp.backcatalog`): the videos go into the
queue a few at a time, after every other job, with `BACKCATALOG_RATE_LIMIT`, paused (never
worked around) by a bot check, repeated network failures or a full disk, and continued after a
restart. Nothing new is decided here except what is specific to a playlist:

* **The names come from the server's own listing**, never from the page: the folder (a video's
  channel, or a music track's artist with " - Topic" removed) and the title of every video are
  what YouTube says, put through `sanitize_name`. The page may send ONE override per run (the
  confirmed folder or artist, and the album of music), exactly like the sections of the download
  dialog; empty means "each video's own".
* **The options are the download's**: resolution and SponsorBlock go through the very same
  `apiutil.job_options` the single download uses (so the same rights apply), and every job is
  built with `YoutubeJobMetadata`, the one model of a YouTube job. A run has no path of its own
  to the queue.
* **Playlist order is kept.** The run queues the videos in the order of the playlist.
* **Shorts are always left out** (and running streams and premieres), the same rules the popup
  uses (`video_filter.tile_skip_reason`), so what the person saw and what the run takes agree.
  Videos the queue already knows (a job in ANY state) are left out and counted.
* **Music without an album** is filed as `Singles` under the artist; the playlist's name is
  never an album.

The list is kept in the database (`backcatalog_videos` with a JSON `payload` per video), so a
restart or an update continues where the run was.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import accounts, jobs, playlist_store
from .backcatalog import (
    PREVIEW_SECONDS,
    Candidate,
    Run,
    create_playlist_run,
    estimate_bytes,
)
from .channel_videos import MAX_CATALOGUE, ChannelLister, PlaylistEntry, PlaylistListing
from .db import Database
from .metadata import sanitize_name
from .playlist_store import Playlist
from .playlists import SINGLES, artist_of
from .video_filter import tile_skip_reason
from .youtube import ProbeError
from .youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id

logger = logging.getLogger(__name__)

PACED_FROM = 50  # a download of this many videos or more is a paced run (owner decision, #156)
TARGETS = ("video", "music")


class NothingToDownload(Exception):
    """Every selected video is known to the queue, a Short or no longer in the playlist."""


@dataclass(frozen=True)
class RunOptions:
    """What the dialog confirmed for the whole run. `channel` and `album` are overrides: None
    means each video's own folder or artist, and "Singles" for music without an album."""

    target: str = "video"
    audio_only: bool = False
    max_height: int | None = None
    sponsorblock: str | None = None
    channel: str | None = None
    album: str | None = None


@dataclass(frozen=True)
class PlaylistPreview:
    """What a run would take: the answer of the confirmation, and the list `start` stores."""

    playlist_id: str
    title: str
    owner: str
    candidates: tuple[Candidate, ...]
    listed: int
    known: int
    skipped: dict[str, int]
    missing: int  # selected, but not (any more) in the listing
    estimate_bytes: int | None
    estimate_partial: bool

    def as_dict(
        self, free_bytes: int | None = None, rate_limit: int | None = None
    ) -> dict[str, Any]:
        return {
            "count": len(self.candidates),
            "listed": self.listed,
            "known": self.known,
            "skipped": self.skipped,
            "missing": self.missing,
            "estimate_bytes": self.estimate_bytes,
            "estimate_partial": self.estimate_partial,
            "free_bytes": free_bytes,
            "rate_limit": rate_limit,
            "paced_from": PACED_FROM,
        }


def _name_of(entry: PlaylistEntry, listing: PlaylistListing, options: RunOptions) -> str:
    """The folder (a video) or the artist (music) of one entry."""
    if options.channel:
        return options.channel
    own = artist_of(entry.channel) if options.target == "music" else entry.channel
    return sanitize_name(own, sanitize_name(listing.owner, "YouTube"))


class PlaylistRuns:
    """`preview` and `start` (the API's side) and `queue` (the manager's side, one video)."""

    def __init__(
        self,
        db: Database,
        lister: ChannelLister,
        *,
        default_height: Callable[[], int] = lambda: 1080,
        disk_path: Path | None = None,
        usage: Callable[[Path], Any] = shutil.disk_usage,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rate_limit: int = 1024**2,
    ):
        self.db = db
        self.lister = lister
        self.rate_limit = rate_limit  # bytes per second, only to tell the person in the question
        self._default_height = default_height
        self._disk_path = disk_path
        self._usage = usage
        self._clock = clock
        self._listings: dict[str, tuple[datetime, PlaylistListing]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ------------------------------------------------------------------ the manager's side

    def get(self, ref_id: int) -> Playlist | None:
        return playlist_store.get(self.db, ref_id)

    def queue(
        self, run: Run, video_id: str, payload: str | None, followers: list[int]
    ) -> int | None:
        """Queue one video of a run; the job id, or None when the video must be settled instead
        (unreadable stored data, or the queue knows the video by now)."""
        row = self.get(run.playlist_ref) if run.playlist_ref is not None else None
        try:
            data = json.loads(payload or "")
            if not isinstance(data, dict):
                raise ValueError("not an object")
            metadata = YoutubeJobMetadata.model_validate(
                {
                    **data,
                    "video_id": video_id,
                    "backcatalog": True,
                    # the finished file is told to Jellyfin as a part of this playlist (#156)
                    **({"playlist": row.playlist_id} if row is not None else {}),
                }
            )
        except (ValueError, ValidationError):
            logger.warning(
                "playlist run: stored video data unreadable",
                extra={"run_id": run.id, "video_id": video_id},
            )
            return None
        external_id = job_external_id(video_id, metadata.target)
        if jobs.find_job(self.db, JOB_TYPE, external_id) is not None:
            return None  # queued since the list was made: not ours to repeat
        job, outcome = jobs.submit_job(
            self.db,
            JOB_TYPE,
            external_id,
            metadata.to_json(),
            retry_failed=False,
            backcatalog_run_id=run.id,
        )
        if outcome != "created":
            return None
        for follower in followers:
            accounts.add_job_owner(self.db, job.id, follower)
        return job.id

    # ------------------------------------------------------------------ the API's side

    def free_bytes(self) -> int | None:
        if self._disk_path is None:
            return None
        try:
            return int(self._usage(self._disk_path).free)
        except OSError:
            return None

    def _lock(self, playlist_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(playlist_id, threading.Lock())

    def _listing(self, playlist_id: str, *, fresh: bool = False) -> PlaylistListing:
        """The whole playlist (up to `MAX_CATALOGUE`), one listing at a time per playlist and kept
        for `PREVIEW_SECONDS`, so the confirmation and Start share one set of YouTube requests.
        Raises ProbeError (a bot check is reported, not worked around)."""
        with self._lock(playlist_id):
            kept = self._listings.get(playlist_id)
            if (
                not fresh
                and kept is not None
                and self._clock() - kept[0] <= timedelta(seconds=PREVIEW_SECONDS)
            ):
                return kept[1]
            listing = self.lister.list_playlist(playlist_id, MAX_CATALOGUE)
            with self._guard:
                self._listings[playlist_id] = (self._clock(), listing)
                for old in [
                    key
                    for key, (at, _) in self._listings.items()
                    if self._clock() - at > timedelta(seconds=PREVIEW_SECONDS)
                ]:
                    del self._listings[old]
            return listing

    def relist(self, playlist_id: str) -> PlaylistListing:
        """The whole playlist asked afresh (the poller's look, never from the ten-minute cache of
        a preview). Raises ProbeError."""
        return self._listing(playlist_id, fresh=True)

    def order(self, playlist_id: str) -> dict[str, int] | None:
        """The place of each video in the playlist, from the listing (kept ten minutes), or None
        when YouTube cannot be asked right now (a bot check is not worked around: the caller keeps
        the order it has)."""
        try:
            listing = self._listing(playlist_id)
        except ProbeError:
            return None
        return {entry.video_id: index for index, entry in enumerate(listing.entries)}

    def preview(
        self, playlist_id: str, selection: str | tuple[str, ...], options: RunOptions
    ) -> PlaylistPreview:
        """Work out what a run over `selection` (`"all"` or video ids) would take."""
        listing = self._listing(playlist_id)
        wanted = None if selection == "all" else set(selection)
        known_ids = {
            row["external_id"]
            for row in self.db.query("SELECT external_id FROM jobs WHERE type = ?", (JOB_TYPE,))
        }
        skipped = {"live": 0, "premiere": 0, "short": 0}
        candidates: list[Candidate] = []
        known = 0
        found: set[str] = set()
        for entry in listing.entries:
            if wanted is not None and entry.video_id not in wanted:
                continue
            found.add(entry.video_id)
            if job_external_id(entry.video_id, options.target) in known_ids:
                known += 1
                continue
            reason = tile_skip_reason(entry.traits)
            if reason is not None:
                skipped[reason] += 1
                continue
            candidates.append(
                Candidate(
                    entry.video_id,
                    entry.title,
                    entry.duration,
                    self.payload(entry, listing, options),
                )
            )
        height = self._default_height() if options.max_height is None else options.max_height
        size, partial = estimate_bytes([c.duration for c in candidates], height, options.audio_only)
        return PlaylistPreview(
            playlist_id,
            listing.title,
            listing.owner,
            tuple(candidates),
            len(listing.entries),
            known,
            skipped,
            0 if wanted is None else len(wanted - found),
            size,
            partial,
        )

    @staticmethod
    def payload(entry: PlaylistEntry, listing: PlaylistListing, options: RunOptions) -> str:
        data: dict[str, Any] = {
            "channel": _name_of(entry, listing, options),
            "title": sanitize_name(entry.title, entry.video_id),
            "target": options.target,
        }
        if options.audio_only:
            data["audio_only"] = True
        if options.max_height is not None:
            data["max_height"] = options.max_height
        if options.sponsorblock is not None:
            data["sponsorblock"] = options.sponsorblock
        if options.target == "music":
            data["album"] = options.album or SINGLES
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    def start(
        self,
        playlist_id: str,
        selection: str | tuple[str, ...],
        options: RunOptions,
        account_id: int | None,
    ) -> Run:
        """Begin a run with the videos `preview` would take. Raises RunActive (this playlist has a
        run that is running or paused), NothingToDownload, ProbeError."""
        found = self.preview(playlist_id, selection, options)
        if not found.candidates:
            raise NothingToDownload
        row = playlist_store.remember(self.db, playlist_id, found.title, found.owner)
        run = create_playlist_run(self.db, row.id, found.candidates, account_id)
        logger.info(
            "playlist run started",
            extra={"playlist_id": playlist_id, "run_id": run.id, "videos": run.total},
        )
        return run
