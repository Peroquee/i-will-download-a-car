"""Loading a channel's whole back catalogue, throttled (issue #137).

Since #154 the same runs, pacing, pausing and settling serve a Mediathek subscription's
"load all" (`mediathek_id` instead of `subscription_id`, `payload` on the videos); what is
kind-specific lives in `ytp.mediathek_core.MediathekRuns`. Since #156 they also serve a big
playlist download (`playlist_ref`; `ytp.playlist_runs.PlaylistRuns`). The text below is written
for a channel.

A subscription normally takes only the videos that appear after subscribing (`backfill` reaches
back as far as the RSS feed: 15). A **run** takes every older video of the channel too, slowly:

* **Start.** `Backcatalog.preview` lists the channel with the same flat yt-dlp listing the poller
  uses (nothing is downloaded, no video is looked at one by one), drops what the poller drops
  (live streams, premieres, Shorts: `video_filter.skip_reason`, judged from the listing's own
  fields) and what the queue already knows (a job in ANY state), and counts the rest with a rough
  size estimate. `start` keeps exactly that list in the database (`backcatalog_videos`).
* **Pacing.** `BackcatalogManager.tick` (a scheduled job, every 30 s) keeps at most `WAITING_MAX`
  jobs of the run waiting and adds the next ones as they finish. Back-catalogue jobs sort AFTER
  every other job (`jobs.QUEUE_ORDER`), carry `backcatalog_run_id` and `backcatalog: true`, and
  are downloaded with `BACKCATALOG_RATE_LIMIT`. One YouTube worker serves the queue and never
  interrupts a download: a new video can wait for the file that is running.
* **Pausing.** A run is paused by a person (`manual`), by YouTube asking for a check (`bot_check`:
  at once, 6 h), by repeated `network` failures (2 in a row, 6 h), or by a full disk (`disk`, until
  someone continues). A paused run's waiting jobs are not claimed (`jobs.claim_next_queued`). The
  pause is never worked around: no cookies, no other address, no tight retry loop. The video that
  hit the check is queued again (a fresh job) after the pause, at most `MAX_ATTEMPTS` times.
* **Cancelling.** Deletes the run's waiting jobs; the download that is running finishes, finished
  files stay. Deleting (not cancelling) them keeps those videos free for a later run.
* **Restart-safe.** Everything the manager does is read from the database each tick; the pause
  end is a stored time.
* **Never automatic.** A run is started by a person only; the poller never queues the back
  catalogue (docs/youtube.md).
"""

from __future__ import annotations

import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import accounts, jobs, skipped_videos
from .channel_videos import ChannelLister
from .db import Database
from .metadata import sanitize_name
from .subscriptions import Subscription
from .timeutil import now_text, parse_time_or_none
from .video_filter import skip_reason
from .youtube_download import MIN_FREE_BYTES
from .youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id

logger = logging.getLogger(__name__)

WAITING_MAX = 3  # back-catalogue jobs waiting in the queue at any time
TICK_SECONDS = 30
PAUSE_HOURS = 6  # after a bot check or repeated network failures
NETWORK_STREAK = 2  # network failures in a row that pause the run (a bot check pauses at once)
MAX_ATTEMPTS = 3  # downloads of one video lost to passing failures before it counts as failed
# Stop with less free space than this: the waiting jobs must not run into the downloader's own
# guard (MIN_FREE_BYTES) one by one.
DISK_FREE_BYTES = 2 * MIN_FREE_BYTES
PREVIEW_SECONDS = 600  # a listing is reused by "start" for this long
TRANSIENT_KINDS = frozenset({"bot_check", "network"})

STATUSES = ("running", "paused", "done", "cancelled")
REASONS = ("manual", "bot_check", "network", "disk")

# Typical size of a YouTube video stream with audio, Mbit/s by height cap. A rough guide for the
# confirmation, shown as an estimate ("best" counts as the biggest).
MBIT_PER_SECOND = {360: 0.7, 480: 1.2, 720: 2.5, 1080: 4.5, 1440: 9.0, 2160: 16.0}
AUDIO_MBIT_PER_SECOND = 0.13


class RunActive(Exception):
    """The channel already has a run that is running or paused."""


@dataclass(frozen=True)
class Run:
    id: int
    # A run belongs to a YouTube channel (`subscription_id`), since #154 to a Mediathek
    # subscription (`mediathek_id`) or, since #156, to a playlist (`playlist_ref`): exactly one of
    # the three is set.
    subscription_id: int | None
    status: str
    reason: str | None
    paused_until: str | None
    total: int
    fail_streak: int
    started_by: int | None
    created_at: str
    updated_at: str
    mediathek_id: int | None = None
    playlist_ref: int | None = None

    @classmethod
    def from_row(cls, row: Any) -> Run:
        return cls(
            id=row["id"],
            subscription_id=row["subscription_id"],
            mediathek_id=row["mediathek_id"],
            playlist_ref=row["playlist_ref"],
            status=row["status"],
            reason=row["reason"],
            paused_until=row["paused_until"],
            total=row["total"],
            fail_streak=row["fail_streak"],
            started_by=row["started_by"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass(frozen=True)
class Candidate:
    video_id: str
    title: str
    duration: int
    # What a run needs to queue the item later (a Mediathek item: JSON of `ProgrammeItem`, the API
    # has no lookup by id); None for a YouTube video.
    payload: str | None = None


@dataclass(frozen=True)
class Preview:
    """What a run would take: the answer of the confirmation, and the list `start` stores."""

    candidates: tuple[Candidate, ...]
    listed: int
    known: int
    skipped: dict[str, int]
    skipped_videos: tuple[tuple[str, str, str], ...]  # (video_id, reason, title)
    estimate_bytes: int | None
    estimate_partial: bool

    def as_dict(self, free_bytes: int | None = None) -> dict[str, Any]:
        return {
            "count": len(self.candidates),
            "listed": self.listed,
            "known": self.known,
            "skipped": self.skipped,
            "estimate_bytes": self.estimate_bytes,
            "estimate_partial": self.estimate_partial,
            "free_bytes": free_bytes,
        }


def estimate_bytes(
    durations: list[int], max_height: int, audio_only: bool
) -> tuple[int | None, bool]:
    """(bytes, partial): the rough size of videos of these durations at the height cap, and
    whether some video has no known duration (then the figure is a lower bound). None when no
    duration is known at all."""
    known = [seconds for seconds in durations if seconds > 0]
    if not known:
        return None, bool(durations)
    mbit = AUDIO_MBIT_PER_SECOND if audio_only else MBIT_PER_SECOND.get(max_height, 16.0)
    return int(sum(known) * mbit * 125_000), len(known) < len(durations)


# ---------------------------------------------------------------------------------- storage


def get_run(db: Database, subscription_id: int) -> Run | None:
    rows = db.query("SELECT * FROM backcatalog_runs WHERE subscription_id = ?", (subscription_id,))
    return Run.from_row(rows[0]) if rows else None


def get_mediathek_run(db: Database, mediathek_id: int) -> Run | None:
    rows = db.query("SELECT * FROM backcatalog_runs WHERE mediathek_id = ?", (mediathek_id,))
    return Run.from_row(rows[0]) if rows else None


def get_playlist_run(db: Database, playlist_ref: int) -> Run | None:
    rows = db.query("SELECT * FROM backcatalog_runs WHERE playlist_ref = ?", (playlist_ref,))
    return Run.from_row(rows[0]) if rows else None


def runs_of(db: Database, statuses: tuple[str, ...]) -> list[Run]:
    marks = ", ".join("?" for _ in statuses)
    rows = db.query(
        f"SELECT * FROM backcatalog_runs WHERE status IN ({marks}) ORDER BY id", statuses
    )
    return [Run.from_row(row) for row in rows]


def counts(db: Database, run: Run) -> dict[str, int]:
    """`done` (settled and not failed), `failed`, `waiting` (queued jobs), `running`
    (downloading or organizing), `todo` of one run."""
    rows = db.query(
        "SELECT v.state AS state, j.status AS status, COUNT(*) AS n FROM backcatalog_videos v "
        "LEFT JOIN jobs j ON j.id = v.job_id WHERE v.run_id = ? GROUP BY v.state, j.status",
        (run.id,),
    )
    result = {"done": 0, "failed": 0, "waiting": 0, "running": 0, "todo": 0}
    for row in rows:
        if row["state"] == "todo":
            result["todo"] += row["n"]
        elif row["state"] == "queued":
            result["waiting" if row["status"] == "queued" else "running"] += row["n"]
        elif row["status"] in ("failed", "cancelled"):
            result["failed"] += row["n"]
        else:
            result["done"] += row["n"]
    return result


def view(db: Database, run: Run | None) -> dict[str, Any] | None:
    """The run as `GET /api/subscriptions` shows it."""
    if run is None:
        return None
    found = counts(db, run)
    return {
        "status": run.status,
        "reason": run.reason,
        "paused_until": run.paused_until,
        "total": run.total,
        "done": found["done"],
        "failed": found["failed"],
        "waiting": found["waiting"] + found["running"],
        "started_at": run.created_at,
    }


def _set_status(
    db: Database,
    run_id: int,
    status: str,
    reason: str | None = None,
    paused_until: str | None = None,
    *,
    expected: tuple[str, ...],
    streak: int | None = None,
) -> bool:
    marks = ", ".join("?" for _ in expected)
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE backcatalog_runs SET status = ?, reason = ?, paused_until = ?, "
            "fail_streak = COALESCE(?, fail_streak), "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            f"WHERE id = ? AND status IN ({marks})",
            (status, reason, paused_until, streak, run_id, *expected),
        )
        return cursor.rowcount == 1


def pause(db: Database, run: Run, reason: str, until: datetime | None = None) -> bool:
    return _set_status(
        db,
        run.id,
        "paused",
        reason,
        now_text(until) if until is not None else None,
        expected=("running",),
    )


def resume(db: Database, run: Run) -> bool:
    """Continue a paused run (also before an automatic pause is over)."""
    return _set_status(db, run.id, "running", expected=("paused",), streak=0)


def cancel(db: Database, run: Run) -> int | None:
    """End the run; its waiting jobs are deleted, the running download finishes. Returns how
    many waiting jobs were removed, or None if the run was not running or paused."""
    with db.transaction() as conn:
        changed = conn.execute(
            "UPDATE backcatalog_runs SET status = 'cancelled', reason = NULL, paused_until = NULL, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status IN ('running', 'paused')",
            (run.id,),
        ).rowcount
        if changed != 1:
            return None
        return remove_waiting_jobs(conn, run.id)


def remove_waiting_jobs(conn: Any, run_id: int) -> int:
    """Delete the jobs of a run that have not started (their owners go with them)."""
    return conn.execute(
        "DELETE FROM jobs WHERE backcatalog_run_id = ? AND status = 'queued'", (run_id,)
    ).rowcount


def create_run(
    db: Database, subscription_id: int, candidates: tuple[Candidate, ...], account_id: int | None
) -> Run:
    """Store a new run with its list. A finished or cancelled run of the channel is replaced
    (RunActive for one that is running or paused)."""
    return _store_run(db, "subscription_id", subscription_id, candidates, account_id)


def create_mediathek_run(
    db: Database, mediathek_id: int, candidates: tuple[Candidate, ...], account_id: int | None
) -> Run:
    """The same for a Mediathek subscription (#154): one table, one manager."""
    return _store_run(db, "mediathek_id", mediathek_id, candidates, account_id)


def create_playlist_run(
    db: Database, playlist_ref: int, candidates: tuple[Candidate, ...], account_id: int | None
) -> Run:
    """The same for a playlist (#156): the candidates' payloads hold what each video needs."""
    return _store_run(db, "playlist_ref", playlist_ref, candidates, account_id)


def _store_run(
    db: Database,
    column: str,
    owner_id: int,
    candidates: tuple[Candidate, ...],
    account_id: int | None,
) -> Run:
    with db.transaction() as conn:
        return store_run_in(conn, column, owner_id, candidates, account_id)


def store_run_in(
    conn: Any,
    column: str,
    owner_id: int,
    candidates: tuple[Candidate, ...],
    account_id: int | None,
) -> Run:
    """`create_run` inside the caller's transaction (a Mediathek subscription and its run are made
    together, #154)."""
    assert column in ("subscription_id", "mediathek_id", "playlist_ref")  # never user input: SQL
    old = conn.execute(f"SELECT * FROM backcatalog_runs WHERE {column} = ?", (owner_id,)).fetchone()
    if old is not None:
        if old["status"] in ("running", "paused"):
            raise RunActive
        conn.execute("DELETE FROM backcatalog_runs WHERE id = ?", (old["id"],))
    cursor = conn.execute(
        f"INSERT INTO backcatalog_runs ({column}, total, started_by) VALUES (?, ?, ?)",
        (owner_id, len(candidates), account_id),
    )
    run_id = cursor.lastrowid
    conn.executemany(
        "INSERT INTO backcatalog_videos (run_id, position, video_id, title, payload) "
        "VALUES (?, ?, ?, ?, ?)",
        [(run_id, index, c.video_id, c.title, c.payload) for index, c in enumerate(candidates)],
    )
    row = conn.execute("SELECT * FROM backcatalog_runs WHERE id = ?", (run_id,)).fetchone()
    return Run.from_row(row)


def sweep_orphans(db: Database) -> int:
    """Delete the waiting jobs of runs that no longer exist (the channel was unsubscribed: the
    run went with it by cascade, its jobs did not)."""
    with db.transaction() as conn:
        return conn.execute(
            "DELETE FROM jobs WHERE status = 'queued' AND backcatalog_run_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM backcatalog_runs r WHERE r.id = backcatalog_run_id)"
        ).rowcount


# ---------------------------------------------------------------------------------- service


class Backcatalog:
    """Preview, start and control of the runs (the API's side). The manager's tick is separate."""

    def __init__(
        self,
        db: Database,
        lister: ChannelLister,
        worker: Any | None,
        *,
        default_height: Callable[[], int] = lambda: 1080,
        disk_path: Path | None = None,
        usage: Callable[[Path], Any] = shutil.disk_usage,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rate_limit: int = 1024**2,
    ):
        self.db = db
        self.lister = lister
        self.worker = worker
        self.rate_limit = rate_limit  # bytes per second, only to tell the person in the question
        self._default_height = default_height
        self._disk_path = disk_path
        self._usage = usage
        self._clock = clock
        self._previews: dict[int, tuple[datetime, Preview]] = {}
        self._lock = threading.Lock()

    def free_bytes(self) -> int | None:
        if self._disk_path is None:
            return None
        try:
            return int(self._usage(self._disk_path).free)
        except OSError:
            return None

    def preview(self, sub: Subscription) -> Preview:
        """List the channel and work out what a run would take. Raises ProbeError (a bot check
        is reported, not worked around)."""
        entries = self.lister.list_catalogue(sub.channel_id)
        known_ids = {
            row["external_id"]
            for row in self.db.query("SELECT external_id FROM jobs WHERE type = ?", (JOB_TYPE,))
        }
        judged = skipped_videos.skipped_ids(self.db, sub.id)
        skipped = {"live": 0, "premiere": 0, "short": 0}
        skipped_rows: list[tuple[str, str, str]] = []
        candidates: list[Candidate] = []
        known = 0
        for entry in entries:
            if job_external_id(entry.video_id, sub.target) in known_ids:
                known += 1
                continue
            reason = skip_reason(entry.traits)
            if reason is not None:
                skipped[reason] += 1
                if entry.video_id not in judged:
                    skipped_rows.append((entry.video_id, reason, entry.title))
                continue
            if entry.video_id in judged:
                continue  # the poller judged it before: live, premiere or short
            candidates.append(Candidate(entry.video_id, entry.title, entry.duration))
        height = self._default_height() if sub.max_height is None else sub.max_height
        size, partial = estimate_bytes(
            [c.duration for c in candidates], height, sub.audio_only and sub.target == "podcast"
        )
        found = Preview(
            tuple(candidates), len(entries), known, skipped, tuple(skipped_rows), size, partial
        )
        with self._lock:
            self._previews[sub.id] = (self._clock(), found)
        return found

    def start(self, sub: Subscription, account_id: int | None) -> Run:
        """Begin a run with the list of the last preview (a fresh one if it is old).
        Raises RunActive, ProbeError."""
        with self._lock:
            kept = self._previews.pop(sub.id, None)
        if kept is not None and self._clock() - kept[0] <= timedelta(seconds=PREVIEW_SECONDS):
            found = kept[1]
        else:
            found = self.preview(sub)
            with self._lock:
                self._previews.pop(sub.id, None)
        run = create_run(self.db, sub.id, found.candidates, account_id)
        for video_id, reason, title in found.skipped_videos:
            skipped_videos.record(self.db, sub.id, video_id, reason, title, None)
        logger.info(
            "back catalogue started",
            extra={"subscription_id": sub.id, "run_id": run.id, "videos": run.total},
        )
        return run


# ---------------------------------------------------------------------------------- manager


class BackcatalogManager:
    """The scheduled part: settle, pause, resume and refill every run (see the module text)."""

    def __init__(
        self,
        db: Database,
        subscriptions_get: Callable[[Database, int], Subscription | None],
        worker: Any | None,
        *,
        disk_path: Path | None = None,
        usage: Callable[[Path], Any] = shutil.disk_usage,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        mediathek: Any | None = None,
        playlists: Any | None = None,
    ):
        self.db = db
        self._get = subscriptions_get
        self.worker = worker
        # The Mediathek side of the runs (#154, `ytp.mediathek_core.MediathekRuns`): the manager
        # does the pacing, pausing and settling for both kinds; this does what is kind-specific.
        self._mediathek = mediathek
        # The playlist side (#156, `ytp.playlist_runs.PlaylistRuns`): a one-off paced download of a
        # big playlist; what is kind-specific (the stored names and options of each video) is there.
        self._playlists = playlists
        self._disk_path = disk_path
        self._usage = usage
        self._clock = clock

    def tick(self) -> int:
        """One pass over every running or paused run. Returns how many jobs were queued."""
        queued = 0
        sweep_orphans(self.db)
        for run in runs_of(self.db, ("running", "paused")):
            try:
                queued += self._tick_run(run)
            except Exception:  # one run must not stop the others
                logger.exception("back catalogue tick failed", extra={"run_id": run.id})
        if queued and self.worker is not None:
            self.worker.wake()
        if queued and self._mediathek is not None:
            self._mediathek.wake()
        return queued

    def _tick_run(self, run: Run) -> int:
        if run.mediathek_id is not None:
            sub = self._mediathek.get(run.mediathek_id) if self._mediathek is not None else None
        elif run.playlist_ref is not None:
            sub = self._playlists.get(run.playlist_ref) if self._playlists is not None else None
        else:
            sub = self._get(self.db, run.subscription_id)  # type: ignore[arg-type]
        if sub is None:
            return 0  # the subscription is going away (the cascade removes the run)
        self._settle(run)
        run = self._current(run)
        if run.status == "paused":
            until = parse_time_or_none(run.paused_until)
            if run.reason != "manual" and until is not None and until <= self._clock():
                resume(self.db, run)
                logger.info("back catalogue continues", extra={"run_id": run.id})
                run = self._current(run)
        if run.status != "running":
            return 0
        if self._disk_is_full(run):
            return 0
        queued = self._refill(run, sub)
        self._finish_if_done(run)
        return queued

    def _current(self, run: Run) -> Run:
        rows = self.db.query("SELECT * FROM backcatalog_runs WHERE id = ?", (run.id,))
        return Run.from_row(rows[0]) if rows else run

    # -- finished and failed jobs

    def _settle(self, run: Run) -> None:
        """Move the videos whose job ended on: done and failed ones become `settled`; a download
        lost to a bot check or the network goes back to `todo` (its failed job is deleted so the
        video can be queued afresh), and may pause the run."""
        rows = self.db.query(
            "SELECT v.video_id AS video_id, v.attempts AS attempts, j.id AS job_id, "
            "j.status AS status, j.failure_kind AS kind "
            "FROM backcatalog_videos v LEFT JOIN jobs j ON j.id = v.job_id "
            "WHERE v.run_id = ? AND v.state = 'queued'",
            (run.id,),
        )
        pause_reason: str | None = None
        streak = run.fail_streak
        for row in rows:
            status = row["status"]
            if status in ("queued", "downloading", "organizing"):
                continue
            if status == "done":
                streak = 0
                self._mark(run, row["video_id"], "settled")
            elif status == "failed" and row["kind"] in TRANSIENT_KINDS:
                attempts = row["attempts"] + 1
                streak = streak + 1 if row["kind"] == "network" else streak
                if attempts >= MAX_ATTEMPTS:
                    self._mark(run, row["video_id"], "settled", attempts=attempts)
                else:
                    with self.db.transaction() as conn:
                        conn.execute("DELETE FROM jobs WHERE id = ?", (row["job_id"],))
                        conn.execute(
                            "UPDATE backcatalog_videos SET state = 'todo', job_id = NULL, "
                            "attempts = ? WHERE run_id = ? AND video_id = ?",
                            (attempts, run.id, row["video_id"]),
                        )
                if row["kind"] == "bot_check":
                    pause_reason = "bot_check"
                elif streak >= NETWORK_STREAK and pause_reason is None:
                    pause_reason = "network"
            else:
                # failed for its own reasons (members only, private, ...), cancelled by a person,
                # or the job is gone: the run is done with this video
                self._mark(run, row["video_id"], "settled")
                if run.mediathek_id is not None and row["kind"] == "gone":
                    self._mediathek.mark_gone(run.mediathek_id, row["video_id"])  # type: ignore[union-attr]
        if streak != run.fail_streak:
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE backcatalog_runs SET fail_streak = ? WHERE id = ?", (streak, run.id)
                )
        if pause_reason is not None and run.status == "running":
            until = self._clock() + timedelta(hours=PAUSE_HOURS)
            if pause(self.db, run, pause_reason, until):
                logger.warning(
                    "back catalogue paused",
                    extra={"run_id": run.id, "reason": pause_reason, "hours": PAUSE_HOURS},
                )

    def _mark(self, run: Run, video_id: str, state: str, *, attempts: int | None = None) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE backcatalog_videos SET state = ?, attempts = COALESCE(?, attempts) "
                "WHERE run_id = ? AND video_id = ?",
                (state, attempts, run.id, video_id),
            )

    # -- disk

    def _disk_is_full(self, run: Run) -> bool:
        if self._disk_path is None:
            return False
        try:
            free = int(self._usage(self._disk_path).free)
        except OSError:
            return False  # cannot tell: the downloader's own guard still protects the disk
        if free >= DISK_FREE_BYTES:
            return False
        if pause(self.db, run, "disk"):
            logger.warning(
                "back catalogue stopped: the disk is too full",
                extra={"run_id": run.id, "free_mib": free // 1024**2},
            )
        return True

    # -- refilling

    def _refill(self, run: Run, sub: Subscription) -> int:
        """Queue the next videos until `WAITING_MAX` of the run are waiting. A video the queue
        knows by now (or one that cannot be queued) is settled and does not use up a place."""
        if run.playlist_ref is not None:
            # a one-off run: the jobs are the starter's; a subscribed playlist's run belongs to
            # everybody who follows it (#156)
            followers = accounts.followers(self.db, "playlist", run.playlist_ref) or (
                [run.started_by] if run.started_by is not None else []
            )
        else:
            kind = "mediathek" if run.mediathek_id is not None else "channel"
            followers = accounts.followers(self.db, kind, sub.id)
        queued = 0
        while True:
            room = WAITING_MAX - counts(self.db, run)["waiting"]
            if room <= 0:
                return queued
            todo = self.db.query(
                "SELECT video_id, title, payload FROM backcatalog_videos "
                "WHERE run_id = ? AND state = 'todo' ORDER BY position LIMIT ?",
                (run.id, room),
            )
            if not todo:
                return queued
            for row in todo:
                if run.mediathek_id is not None:
                    queued += self._queue_mediathek(
                        run, sub, row["video_id"], row["payload"], followers
                    )
                elif run.playlist_ref is not None:
                    queued += self._queue_playlist(run, row["video_id"], row["payload"], followers)
                else:
                    queued += self._queue(run, sub, row["video_id"], row["title"], followers)

    def _queue(self, run: Run, sub: Subscription, video_id: str, title: str, followers) -> int:
        """Queue one video of the run; 1 if a job was made, 0 if the video was settled instead."""
        external_id = job_external_id(video_id, sub.target)
        if jobs.find_job(self.db, JOB_TYPE, external_id) is not None:
            # queued since the list was made (by a person or the poller): not ours to repeat
            self._mark(run, video_id, "settled")
            return 0
        metadata = YoutubeJobMetadata(
            video_id=video_id,
            channel=sub.channel_name,
            title=sanitize_name(title, video_id),
            target=sub.target,
            audio_only=sub.audio_only,
            max_height=sub.max_height,
            sponsorblock=sub.sponsorblock,  # None = the server default (#152)
            from_subscription=True,
            backcatalog=True,
        )
        job, outcome = jobs.submit_job(
            self.db,
            JOB_TYPE,
            external_id,
            metadata.to_json(),
            retry_failed=False,
            backcatalog_run_id=run.id,
        )
        if outcome != "created":
            self._mark(run, video_id, "settled")
            return 0
        for follower in followers:
            accounts.add_job_owner(self.db, job.id, follower)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE backcatalog_videos SET state = 'queued', job_id = ? "
                "WHERE run_id = ? AND video_id = ?",
                (job.id, run.id, video_id),
            )
        return 1

    def _queue_mediathek(
        self, run: Run, sub: Any, video_id: str, payload: str | None, followers
    ) -> int:
        """Queue one item of a Mediathek run (#154); 1 if a job was made, 0 if the item was settled
        instead (no longer readable, no usable address, or the queue knows it already)."""
        item = self._mediathek.item(payload)  # type: ignore[union-attr]
        if item is None:
            self._mark(run, video_id, "settled")
            return 0
        outcome = self._mediathek.queue(sub, item, followers, run.id)  # type: ignore[union-attr]
        if not outcome.created or outcome.job_id is None:
            self._mark(run, video_id, "settled")
            return 0
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE backcatalog_videos SET state = 'queued', job_id = ? "
                "WHERE run_id = ? AND video_id = ?",
                (outcome.job_id, run.id, video_id),
            )
        return 1

    def _queue_playlist(self, run: Run, video_id: str, payload: str | None, followers) -> int:
        """Queue one video of a playlist run (#156): 1 if a job was made, 0 if the video was settled
        instead (the stored data is unreadable, or the queue knows the video already)."""
        job_id = self._playlists.queue(run, video_id, payload, followers)  # type: ignore[union-attr]
        if job_id is None:
            self._mark(run, video_id, "settled")
            return 0
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE backcatalog_videos SET state = 'queued', job_id = ? "
                "WHERE run_id = ? AND video_id = ?",
                (job_id, run.id, video_id),
            )
        return 1

    def _finish_if_done(self, run: Run) -> None:
        found = counts(self.db, run)
        if found["todo"] or found["waiting"] or found["running"]:
            return
        if _set_status(self.db, run.id, "done", expected=("running",)):
            logger.info("back catalogue finished", extra={"run_id": run.id, **found})
