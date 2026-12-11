"""Polling the playlists that are subscribed to (issue #156, part 4).

`PlaylistPoller` is the channel poller (`SubscriptionPoller`: which subscriptions are due, a few
at a time and spread out, a longer wait after an error, "check now") with a playlist look in place
of a channel's list. The interval is the server's channel default, always fixed (a playlist has no
learned publishing times).

**A look** asks YouTube for the whole playlist with the flat yt-dlp listing (the restricted
yt-dlp, the proxy and the slots of every other lookup; a bot check is reported, never worked
around). A playlist's RSS feed lists only its latest entries, so the listing is compared with what
the subscription has already seen (`playlist_videos`):

* **A video it does not know is new.** Everything that was in the playlist when it was subscribed
  to is known (the baseline), so nothing old is ever loaded by a poll ("Load whole playlist" is the
  person's own, paced choice). A new video is queued like any subscribed video: Shorts, live streams
  and premieres are left out (`video_filter.skip_reason`, the poller's own rules), the names come
  from the listing, the job belongs to everybody who follows, and a video the queue already knows
  (a job in ANY state) is never queued again by a poll. At most `MAX_NEW_PER_LOOK` per look.
* **A video that is gone is only noted.** After `playlist_subs.ABSENT_AFTER` complete listings in a
  row without it, it is "absent" and the Jellyfin collection / playlist loses it
  (`playlist_sync`). Its files stay on disk, always. An incomplete listing decides nothing.
"""

from __future__ import annotations

import json
import logging

from pydantic import ValidationError

from . import accounts, jobs, playlist_subs
from .channel_videos import PlaylistEntry, PlaylistListing
from .feeds import FeedError
from .playlist_runs import PlaylistRuns, RunOptions
from .poll_schedule import Schedule
from .subscription_poller import SubscriptionPoller
from .video_filter import skip_reason
from .youtube import ProbeError
from .youtube_jobs import JOB_TYPE, YoutubeJobMetadata, is_spotify_playlist_key, job_external_id

logger = logging.getLogger(__name__)

MAX_NEW_PER_LOOK = 50  # more than this is picked up by the next looks, never in one flood


class PlaylistPoller(SubscriptionPoller):
    """See the module text. `worker` is the YouTube worker (woken after a queue)."""

    kind = "playlist"

    def __init__(self, db, runs: PlaylistRuns, worker, **kw):
        super().__init__(db, None, worker, **kw)  # type: ignore[arg-type]
        self.runs = runs

    # -- what differs from the channel poller ----------------------------------------------------

    def _all(self) -> list[playlist_subs.PlaylistSubscription]:  # type: ignore[override]
        # the Spotify playlists have their own poller (`ytp.spotify_poller`)
        return [
            s for s in playlist_subs.list_all(self.db) if not is_spotify_playlist_key(s.playlist_id)
        ]

    def _key(self, sub) -> str:  # type: ignore[no-untyped-def,override]
        return f"playlist:{sub.id}"

    def default_schedule(self) -> Schedule:
        """The server's interval and start time for channels, always fixed."""
        base = (
            self.defaults.schedule("channel")
            if self.defaults is not None
            else Schedule(self.poll_minutes, None, "fixed")
        )
        return Schedule(base.minutes, base.at, "fixed")

    def _fill_history(self, sub) -> None:  # type: ignore[no-untyped-def,override]
        """Nothing to fill: a playlist's videos have no publication history to learn from."""

    def _refresh_logo(self, sub, image_url=None) -> None:  # type: ignore[no-untyped-def,override]
        """A playlist has no logo."""

    def _record(self, sub, error: str | None) -> None:  # type: ignore[no-untyped-def,override]
        playlist_subs.record_poll(self.db, sub.id, error, self._now())

    # -- one look ----------------------------------------------------------------------------------

    def poll(self, sub) -> int:  # type: ignore[no-untyped-def,override]
        """Look at one playlist now. Returns how many videos were queued; raises FeedError (the
        reason is recorded)."""
        try:
            listing = self.runs.relist(sub.playlist_id)
        except ProbeError as error:
            self._record(sub, error.message)
            raise FeedError(error.kind, error.message) from None
        known = playlist_subs.videos(self.db, sub.id)
        followers = accounts.followers(self.db, "playlist", sub.id)
        options = RunOptions(
            target=sub.target,
            audio_only=sub.audio_only,
            max_height=sub.max_height,
            sponsorblock=sub.sponsorblock,
        )
        noted: list[tuple[str, int, str, str]] = []
        queued = 0
        for position, entry in enumerate(listing.entries):
            if entry.video_id in known:
                continue
            if len(noted) >= MAX_NEW_PER_LOOK:
                break  # the rest is new at the next look
            outcome = self._judge(sub, entry, listing, options, followers)
            noted.append((entry.video_id, position, *outcome[:2]))
            queued += outcome[2]
        playlist_subs.note_videos(self.db, sub.id, noted)
        complete = listing.complete and bool(listing.entries)
        changed = playlist_subs.settle_absence(
            self.db, sub.id, {entry.video_id for entry in listing.entries}, complete
        )
        playlist_subs.set_title(self.db, sub.id, listing.title, listing.owner)
        self._record(sub, None)
        logger.info(
            "playlist polled",
            extra={
                "subscription_id": sub.id,
                "listed": len(listing.entries),
                "new": len(noted),
                "queued": queued,
                "left_or_back": changed,
            },
        )
        return queued

    def _judge(
        self,
        sub: playlist_subs.PlaylistSubscription,
        entry: PlaylistEntry,
        listing: PlaylistListing,
        options: RunOptions,
        followers: list[int],
    ) -> tuple[str, str, int]:
        """(state, reason, queued 0/1) of one new video: skipped (a Short, a stream, a premiere),
        queued (a job exists now or already did), or an unusable one."""
        reason = skip_reason(entry.traits)
        external_id = job_external_id(entry.video_id, sub.target)
        if jobs.find_job(self.db, JOB_TYPE, external_id) is not None:
            return "queued", "", 0  # the queue knows it (any state): not ours to repeat
        if reason is not None:
            return "skipped", reason, 0
        try:
            data = json.loads(self.runs.payload(entry, listing, options))
            metadata = YoutubeJobMetadata.model_validate(
                {
                    **data,
                    "video_id": entry.video_id,
                    "playlist": sub.playlist_id,
                    "from_subscription": True,
                }
            )
        except (ValueError, ValidationError):
            logger.warning(
                "playlist video not usable",
                extra={"subscription_id": sub.id, "video_id": entry.video_id},
            )
            return "skipped", "unusable", 0
        job, outcome = jobs.submit_job(
            self.db, JOB_TYPE, external_id, metadata.to_json(), retry_failed=False
        )
        for follower in followers:  # everybody who follows the playlist sees the job
            accounts.add_job_owner(self.db, job.id, follower)
        return "queued", "", 1 if outcome == "created" else 0
