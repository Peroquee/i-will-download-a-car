"""The nightly look at the Spotify playlists that are subscribed to (issue #162, part 2).

`SpotifyPoller` is the playlist poller (`PlaylistPoller`: which subscriptions are due, spread out,
a longer wait after an error, "check now") with a look at Spotify's embed page (`ytp.spotify`) in
place of a YouTube listing, and a fixed interval of a day.

**A look** reads the playlist and compares its tracks with what the subscription has seen
(`playlist_videos`, keyed by Spotify's track id). Everything that was in the playlist when it was
subscribed to is known (the baseline), so nothing old is loaded. A new track is matched to a YouTube
video exactly as in the import (`ytp.spotify_match`):

* **found:** the video is queued as audio-only music with Spotify's names, the same rule as the
  import: fewer than `PACED_FROM` new videos at once, from there on a paced run
  (`create_playlist_run`; a run that is still going leaves the tracks for the next look). A
  video the queue knows already makes no job but still joins the Jellyfin playlist
  (`spotify_members.add_known`).
* **not found:** noted as skipped (`not_found`), not looked for again: nothing is guessed, and a
  night's look must not search YouTube for the same track forever.
* **the search failed** (YouTube is unreachable, a bot check): not noted, the next look tries again.

The embed shows at most 100 tracks (`ytp.spotify.EMBED_LIMIT`), and the playlist's end is the part
that is cut: a playlist of that size cannot be subscribed to (the new tracks would never show up),
and one that grows past it stops seeing new tracks (it says so in `last_error`).
A track that left the playlist is not taken out of the Jellyfin playlist.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import ValidationError

from . import accounts, backcatalog, jobs, playlist_subs
from .backcatalog import Candidate, create_playlist_run
from .feeds import FeedError
from .playlist_poller import PlaylistPoller
from .playlist_runs import PACED_FROM
from .poll_schedule import Schedule
from .spotify import EMBED_LIMIT, SpotifyError
from .spotify_import import Queued, SpotifyImporter, job_payload
from .spotify_members import add_known
from .youtube_jobs import (
    JOB_TYPE,
    YoutubeJobMetadata,
    is_spotify_playlist_key,
    job_external_id,
)

logger = logging.getLogger(__name__)

INTERVAL_MINUTES = 24 * 60
MAX_NEW_PER_LOOK = 100
KIND = {
    "invalid": "not_found",
    "not_found": "not_found",
    "changed": "bad_feed",
    "network": "network",
}


class SpotifyPoller(PlaylistPoller):
    """See the module text."""

    def __init__(self, db, runs, worker, importer: SpotifyImporter, music_library: Path, **kw):
        super().__init__(db, runs, worker, **kw)
        self.importer = importer
        self.music_library = music_library

    def _all(self) -> list[playlist_subs.PlaylistSubscription]:  # type: ignore[override]
        return [
            s for s in playlist_subs.list_all(self.db) if is_spotify_playlist_key(s.playlist_id)
        ]

    def _key(self, sub) -> str:  # type: ignore[no-untyped-def,override]
        return f"spotify:{sub.id}"

    def default_schedule(self) -> Schedule:
        return Schedule(INTERVAL_MINUTES, None, "fixed")

    def poll(self, sub) -> int:  # type: ignore[no-untyped-def,override]
        """Look at one playlist now. Returns how many videos were queued (a paced run counts the
        videos it will queue); raises FeedError (the reason is recorded)."""
        playlist_id = sub.playlist_id.partition(":")[2]
        try:
            playlist = self.importer.read(playlist_id)
        except SpotifyError as error:
            self._record(sub, error.message)
            raise FeedError(KIND.get(error.kind, "network"), error.message) from None
        known = playlist_subs.videos(self.db, sub.id)
        sponsorblock = sub.sponsorblock
        fresh = [
            (position, track)
            for position, track in enumerate(playlist.tracks)
            if track.track_id not in known
        ][:MAX_NEW_PER_LOOK]
        noted: list[tuple[str, int, str, str]] = []
        found: list[Queued] = []
        for position, track in fresh:
            match = self.importer.match_track(track)
            if match.video is None:
                if not match.error:
                    noted.append((track.track_id, position, "skipped", "not_found"))
                continue  # a failed search: the next look tries again
            found.append(Queued(track, match, position))
        queued = self._queue(sub, found, noted, sponsorblock)
        playlist_subs.note_videos(self.db, sub.id, noted)
        playlist_subs.set_title(self.db, sub.id, playlist.name, playlist.owner)
        message = None
        if len(playlist.tracks) >= EMBED_LIMIT:
            message = (
                "Spotify shows only the first 100 tracks of this playlist: "
                "new tracks after the 100th cannot be seen."
            )
        self._record(sub, message)
        logger.info(
            "spotify playlist polled",
            extra={
                "subscription_id": sub.id,
                "listed": len(playlist.tracks),
                "new": len(fresh),
                "found": len(found),
                "queued": queued,
            },
        )
        return queued

    def _queue(self, sub, found: list[Queued], noted: list, sponsorblock) -> int:  # type: ignore[no-untyped-def]
        """The found tracks: known videos join the playlist, new ones become jobs (or a paced
        run). Adds to `noted` what was dealt with."""
        known_ids = {
            row["external_id"]
            for row in self.db.query("SELECT external_id FROM jobs WHERE type = ?", (JOB_TYPE,))
        }
        new: list[Queued] = []
        for item in found:
            video_id = item.match.video.video_id  # type: ignore[union-attr]
            if job_external_id(video_id, "music") in known_ids:
                add_known(self.db, self.music_library, sub.id, video_id, item.position)
                noted.append((item.track.track_id, item.position, "queued", ""))
            else:
                new.append(item)
        if len(new) >= PACED_FROM:
            candidates = tuple(
                Candidate(
                    item.match.video.video_id,  # type: ignore[union-attr]
                    item.track.title,
                    int(item.match.video.duration or item.track.duration or 0),  # type: ignore[union-attr]
                    json.dumps(job_payload(item, sponsorblock), ensure_ascii=False),
                )
                for item in new
            )
            try:
                create_playlist_run(self.db, sub.id, candidates, None)
            except backcatalog.RunActive:
                return 0  # the running run first: these tracks are new at the next look
            noted.extend((i.track.track_id, i.position, "queued", "") for i in new)
            return len(new)
        followers = accounts.followers(self.db, "playlist", sub.id)
        queued = 0
        for item in new:
            video_id = item.match.video.video_id  # type: ignore[union-attr]
            try:
                metadata = YoutubeJobMetadata.model_validate(
                    {
                        **job_payload(item, sponsorblock),
                        "video_id": video_id,
                        "playlist": sub.playlist_id,
                        "from_subscription": True,
                    }
                )
            except (ValueError, ValidationError):
                logger.warning("spotify track not usable", extra={"subscription_id": sub.id})
                noted.append((item.track.track_id, item.position, "skipped", "unusable"))
                continue
            job, outcome = jobs.submit_job(
                self.db,
                JOB_TYPE,
                job_external_id(video_id, "music"),
                metadata.to_json(),
                retry_failed=False,
            )
            for follower in followers:
                accounts.add_job_owner(self.db, job.id, follower)
            noted.append((item.track.track_id, item.position, "queued", ""))
            queued += 1 if outcome == "created" else 0
        return queued
