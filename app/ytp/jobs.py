"""Reading and writing rows of the `jobs` table (issues #9, #13, #18).

Plain functions over `ytp.db.Database`, no ORM. Every value goes in as a query parameter,
never into the SQL text. The unique index on (type, external_id) is what decides "is this
torrent already in the system": the insert itself is the check, so two submissions of the same
magnet at the same moment cannot both create a job.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Literal

from .db import JOB_TYPES, Database, get_state, set_state
from .state_keys import PRIORITY_MAGNET_TRANSFERRING as KEY_MAGNET_TRANSFERRING

MAX_ERROR_LENGTH = 500
MAX_NOTE_LENGTH = 500

Outcome = Literal["created", "requeued", "duplicate"]

# The end states a person may start again (#128): submitting the same thing again, or the retry
# button, puts such a job back in the queue. One place to switch "cancelled jobs can be
# restarted" on or off.
RESTARTABLE = ("failed", "cancelled")
# What a person may ask to download again (#138): a finished job, whose file may have been deleted
# since. A job that waits, downloads or is being filed is never run a second time.
REDOWNLOADABLE = ("done",)
# What a person may cancel: a job that waits or downloads. One that is `organizing` is already
# being filed into the library and is let finish.
CANCELLABLE = ("queued", "downloading")


# The order of the waiting queue (#85, #137): priority, then everything a person or a subscription
# queued before the jobs of a back-catalogue run (which only fill the gaps), then the manual
# position, then age. `{t}` is the table alias ("" or "jobs.").
QUEUE_ORDER = (
    "{t}priority DESC, {t}backcatalog_run_id IS NOT NULL, {t}queue_position IS NULL, "
    "{t}queue_position, {t}id"
)
QUEUE_ORDER_SQL = QUEUE_ORDER.format(t="")
QUEUE_ORDER_JOBS_SQL = QUEUE_ORDER.format(t="jobs.")


@dataclass(frozen=True)
class Job:
    id: int
    type: str
    external_id: str
    metadata: dict[str, Any]
    status: str
    error: str | None
    created_at: str
    updated_at: str
    progress_bytes: int | None = None  # magnet jobs: what the reconciler last saw (#40)
    progress_at: str | None = None  # ... and when that last changed
    priority: int = 0  # 1 = high priority (#51); 0 = a normal download
    note: str | None = None  # a short line about a finished job (#69), e.g. skipped files
    queue_position: int | None = None  # place in the waiting queue (#85); NULL = unordered
    failure_kind: str | None = None  # youtube: the classify() kind of a failed job (#131)
    backcatalog_run_id: int | None = None  # set: queued by a back-catalogue run (#137)

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Job:
        return cls(
            id=row["id"],
            type=row["type"],
            external_id=row["external_id"],
            metadata=json.loads(row["metadata"]),
            status=row["status"],
            error=row["error"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            progress_bytes=row["progress_bytes"],
            progress_at=row["progress_at"],
            priority=row["priority"],
            note=row["note"],
            queue_position=row["queue_position"],
            failure_kind=row["failure_kind"],
            backcatalog_run_id=row["backcatalog_run_id"],
        )


def get_job(db: Database, job_id: int) -> Job | None:
    rows = db.query("SELECT * FROM jobs WHERE id = ?", (job_id,))
    return Job.from_row(rows[0]) if rows else None


def find_job(db: Database, job_type: str, external_id: str) -> Job | None:
    """The job for a thing, if the system has one (any status)."""
    rows = db.query(
        "SELECT * FROM jobs WHERE type = ? AND external_id = ?", (job_type, external_id)
    )
    return Job.from_row(rows[0]) if rows else None


def submit_job(
    db: Database,
    job_type: str,
    external_id: str,
    metadata_json: str,
    source: str | None = None,
    *,
    retry_failed: bool = True,
    redownload: bool = False,
    priority: int = 0,
    backcatalog_run_id: int | None = None,
) -> tuple[Job, Outcome]:
    """Create the job for a thing (`job_type`: one of `db.JOB_TYPES`), or find the existing one.

    The allowed types live in code (#123): the schema no longer has a CHECK for them, so a new
    type is one tuple entry, not a rebuild of `jobs`.

    One transaction; the unique index on (type, external_id) decides, so two simultaneous
    submissions create exactly one job.

    `priority` (1 = high, #51) is stored for a NEW job only; a queued or downloading job can
    change its priority later with `set_priority` (#85). A retried failed job keeps its priority.
    `backcatalog_run_id` (#137) marks a job of a back-catalogue run; like the priority it is
    stored for a NEW job only, and a requeued job keeps it (so a retry stays throttled).

    * "created": a new row with status `queued`.
    * "requeued": it was there with status `failed` or `cancelled` (`RESTARTABLE`); it is queued
      again with the new metadata and the old error cleared (submitting a failed or cancelled
      download again is a retry).
    * "duplicate": it is already in the system and not failed or cancelled; nothing changes and
      the existing job is returned. (With `retry_failed=False`, also when it failed or was
      cancelled: the channel poller must not re-queue a video that failed, or that somebody
      cancelled, over and over; starting one again is the user's decision.)

    `redownload=True` (#138) is a person's answer "yes, download it again" for a job that is
    `done` (`REDOWNLOADABLE`): it is queued again like a retry, with the new metadata and the new
    priority, and no longer a back-catalogue job (a person asked for it). Only routes that ask the
    person pass it; the poller, the subscriptions and the back catalogues never do, so a deleted
    file stays deleted unless somebody asks. A job that is not `done` ignores it.
    """
    if job_type not in JOB_TYPES:
        raise ValueError(f"unknown job type {job_type!r}; expected one of {JOB_TYPES}")
    stored_priority = 1 if priority else 0
    with db.transaction() as conn:
        cursor = conn.execute(
            "INSERT INTO jobs (type, external_id, metadata, source, priority, backcatalog_run_id, "
            "queue_position) VALUES (?, ?, ?, ?, ?, ?, "
            " (SELECT COALESCE(MAX(queue_position), 0) + 1 FROM jobs WHERE status = 'queued')) "
            "ON CONFLICT (type, external_id) DO NOTHING",
            (job_type, external_id, metadata_json, source, stored_priority, backcatalog_run_id),
        )
        outcome: Outcome = "created" if cursor.rowcount == 1 else "duplicate"
        row = conn.execute(
            "SELECT * FROM jobs WHERE type = ? AND external_id = ?", (job_type, external_id)
        ).fetchone()
        if outcome == "duplicate" and redownload and row["status"] in REDOWNLOADABLE:
            conn.execute(
                "UPDATE jobs SET status = 'queued', error = NULL, note = NULL, "
                "failure_kind = NULL, metadata = ?, source = COALESCE(?, source), "
                "priority = ?, backcatalog_run_id = NULL, progress_bytes = NULL, "
                "progress_at = NULL, "
                "queue_position = (SELECT COALESCE(MAX(queue_position), 0) + 1 "
                "                  FROM jobs WHERE status = 'queued') "
                "WHERE id = ?",
                (metadata_json, source, stored_priority, row["id"]),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
            outcome = "requeued"
        elif outcome == "duplicate" and row["status"] in RESTARTABLE and retry_failed:
            conn.execute(
                "UPDATE jobs SET status = 'queued', error = NULL, note = NULL, "
                "failure_kind = NULL, metadata = ?, "
                "source = COALESCE(?, source), progress_bytes = NULL, progress_at = NULL, "
                "queue_position = (SELECT COALESCE(MAX(queue_position), 0) + 1 "
                "                  FROM jobs WHERE status = 'queued') "
                "WHERE id = ?",
                (metadata_json, source, row["id"]),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
            outcome = "requeued"
        return Job.from_row(row), outcome


def states_for(db: Database, job_type: str, external_ids: list[str]) -> dict[str, str]:
    """The jobs the system already has for these things, by external id, for the "already
    downloaded" mark of a tile (#150): `done` (finished; may be offered again, #138), `active`
    (queued, downloading or being filed). A failed or cancelled job is no mark: it can be sent
    again. One query, never the SQL text of a caller."""
    wanted = list(dict.fromkeys(external_ids))
    states: dict[str, str] = {}
    for start in range(0, len(wanted), 400):
        chunk = wanted[start : start + 400]
        marks = ",".join("?" for _ in chunk)
        rows = db.query(
            f"SELECT external_id, status FROM jobs WHERE type = ? AND external_id IN ({marks})",
            (job_type, *chunk),
        )
        for row in rows:
            status = row["status"]
            if status == "done":
                states[row["external_id"]] = "done"
            elif status in ("queued", "downloading", "organizing"):
                states[row["external_id"]] = "active"
    return states


def can_redownload(job: Job) -> bool:
    """May a person ask to download this job again? (#138; one place for every answer.)"""
    return job.status in REDOWNLOADABLE


def submit_magnet_job(
    db: Database,
    infohash: str,
    metadata_json: str,
    magnet: str | None = None,
    *,
    redownload: bool = False,
    priority: int = 0,
) -> tuple[Job, Outcome]:
    """`submit_job` for a magnet link, keyed by its infohash (the link is kept for a retry)."""
    return submit_job(
        db, "magnet", infohash, metadata_json, magnet, redownload=redownload, priority=priority
    )


def claim_next_queued(db: Database, job_type: str) -> Job | None:
    """Take the highest-priority `queued` job of a type and mark it `downloading`.

    High priority wins first, then the manual queue order (#85), then the oldest. While a
    high-priority job of ANY type is
    really downloading, a normal YouTube/podcast job is not claimed at all: it waits in
    `queued` until the high-priority download is done. A high-priority job is always claimable.
    A high-priority MAGNET only counts while its torrent is transferring (#70): a paused,
    queued or stalled torrent must not freeze the normal queues for days.

    The claim is one transaction, so two workers can never take the same job.
    """
    holds = 1 if magnet_transferring(db) else 0
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE type = ? AND status = 'queued' "
            "AND (priority > 0 OR NOT EXISTS ("
            " SELECT 1 FROM jobs hi WHERE hi.status = 'downloading' AND hi.priority > 0 "
            " AND (hi.type <> 'magnet' OR ?))) "
            # a paused or stopped back-catalogue run keeps its waiting jobs back (#137); a job
            # of a finished run (retried by hand) or of a deleted one is an ordinary waiting job
            "AND NOT EXISTS (SELECT 1 FROM backcatalog_runs r "
            " WHERE r.id = jobs.backcatalog_run_id AND r.status = 'paused') "
            f"ORDER BY {QUEUE_ORDER_SQL} LIMIT 1",
            (job_type, holds),
        ).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE jobs SET status = 'downloading' WHERE id = ?", (row["id"],))
        return Job.from_row(
            conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
        )


def queue_order(db: Database, owner_id: int | None = None) -> list[Job]:
    """The queued jobs in claim order: priority, then manual position, then age (#85).

    With `owner_id`, only the jobs that account owns (a non-admin sees and moves only their
    own queue). Positions are global; this is the list the dashboard shows for that account.
    """
    join, params = _visible(owner_id)
    rows = db.query(
        f"SELECT jobs.* FROM jobs{join} WHERE jobs.status = 'queued' "
        f"ORDER BY {QUEUE_ORDER_JOBS_SQL}",
        params,
    )
    return [Job.from_row(row) for row in rows]


def queue_ranks(db: Database, owner_id: int | None = None) -> dict[int, int]:
    """The 1-based place of every queued job in the account's queue (#85)."""
    return {job.id: rank for rank, job in enumerate(queue_order(db, owner_id), start=1)}


def queue_length(db: Database, owner_id: int | None = None) -> int:
    """How many jobs are waiting in the account's queue (#85)."""
    join, params = _visible(owner_id)
    rows = db.query(f"SELECT COUNT(*) AS n FROM jobs{join} WHERE jobs.status = 'queued'", params)
    return rows[0]["n"]


def move_in_queue(
    db: Database, job_id: int, position: int, owner_id: int | None = None
) -> Job | None:
    """Move a queued job to the 1-based `position` of the account's queue (#85).

    Positions are global, but a non-admin only sees their own queued jobs: that list is
    reordered inside the global queue, and the other accounts' jobs keep their slots (and their
    order among each other). Every queued row is renumbered 1..N in one transaction, so
    `claim_next_queued`, the dashboard and the stored positions agree.

    Returns the updated job, or None when the job is not queued (any more), is not visible to
    the account, or `position` is outside the list.
    """
    with db.transaction() as conn:
        join, params = _visible(owner_id)
        visible = [
            row["id"]
            for row in conn.execute(
                f"SELECT jobs.id FROM jobs{join} WHERE jobs.status = 'queued' "
                f"ORDER BY {QUEUE_ORDER_JOBS_SQL}",
                params,
            )
        ]
        if job_id not in visible or not 1 <= position <= len(visible):
            return None
        reordered = [queued_id for queued_id in visible if queued_id != job_id]
        reordered.insert(position - 1, job_id)
        ordered = [
            row["id"]
            for row in conn.execute(
                f"SELECT id FROM jobs WHERE status = 'queued' ORDER BY {QUEUE_ORDER_SQL}"
            )
        ]
        if owner_id is not None:
            slots = [index for index, queued_id in enumerate(ordered) if queued_id in visible]
            for slot, moved_id in zip(slots, reordered, strict=True):
                ordered[slot] = moved_id
        else:
            ordered = reordered
        conn.executemany(
            "UPDATE jobs SET queue_position = ? WHERE id = ?",
            [(rank, queued_id) for rank, queued_id in enumerate(ordered, start=1)],
        )
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return Job.from_row(row)


def requeue_interrupted(db: Database, job_type: str) -> int:
    """After a restart: jobs of a type that were `downloading` or `organizing` start again.

    Only for work the app does itself (YouTube); a torrent is qBittorrent's and is handled by
    the reconciler. Returns how many jobs were put back.
    """
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE jobs SET status = 'queued' "
            "WHERE type = ? AND status IN ('downloading', 'organizing')",
            (job_type,),
        )
        return cursor.rowcount


def mark_failed(db: Database, job_id: int, error: str) -> None:
    """Record why a job failed (shown to the user); the text is cut to a sane length.

    A job that is already `done` or `cancelled` stays as it is (a cancel that came while the
    torrent was being handed over must not turn into a failure, #128)."""
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'failed', error = ?, failure_kind = NULL "
            "WHERE id = ? AND status IN ('queued', 'downloading', 'organizing', 'failed')",
            (error[:MAX_ERROR_LENGTH], job_id),
        )


def cancel(db: Database, job_id: int) -> bool:
    """Move a waiting or downloading job to `cancelled`. False if it is in another status.

    The conditional UPDATE is the check: two clicks, or a download that ends at the same moment,
    produce exactly one winner (a second call, and a call on a finished job, return False)."""
    return transition(db, job_id, "cancelled", expected=CANCELLABLE)


def cancelled_magnet_hashes(db: Database, since: str) -> list[str]:
    """Infohashes of magnet jobs cancelled since `since` (a stored time): the reconciler removes
    their torrents from qBittorrent if a cancel could not (qBittorrent was away)."""
    rows = db.query(
        "SELECT external_id FROM jobs WHERE type = 'magnet' AND status = 'cancelled' "
        "AND updated_at >= ?",
        (since,),
    )
    return [row["external_id"] for row in rows]


def active_magnet_jobs(db: Database) -> list[Job]:
    """Magnet jobs that are not finished (the reconciler's work list), oldest first."""
    rows = db.query(
        "SELECT * FROM jobs WHERE type = 'magnet' "
        "AND status IN ('queued', 'downloading', 'organizing') ORDER BY id"
    )
    return [Job.from_row(row) for row in rows]


def transition(
    db: Database,
    job_id: int,
    to: str,
    *,
    expected: tuple[str, ...],
    error: str | None = None,
    note: str | None = None,
    failure_kind: str | None = None,
) -> bool:
    """Move a job to status `to` only if it is still in one of the `expected` statuses.

    Returns False if someone else changed it meanwhile (so two actors never both win).
    `error` is stored (cut to length) for `failed`, and cleared for every other status.
    `note` is the short line a finished job may carry (#69); it is stored on `done` and
    cleared on every other transition (a job that runs again starts clean).
    `failure_kind` is the classify() kind of a failed YouTube job (#131), stored only with
    `failed` and cleared on every other transition.
    """
    marks = ", ".join("?" for _ in expected)
    with db.transaction() as conn:
        cursor = conn.execute(
            f"UPDATE jobs SET status = ?, error = ?, note = ?, failure_kind = ? "
            f"WHERE id = ? AND status IN ({marks})",
            (
                to,
                error[:MAX_ERROR_LENGTH] if error else None,
                note[:MAX_NOTE_LENGTH] if note else None,
                (failure_kind or None) if to == "failed" else None,
                job_id,
                *expected,
            ),
        )
        return cursor.rowcount == 1


def record_progress(db: Database, job_id: int, done_bytes: int, at: str) -> None:
    """Remember how much of a torrent exists and when that was last seen to change (#40)."""
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET progress_bytes = ?, progress_at = ? WHERE id = ?",
            (done_bytes, at, job_id),
        )


def _visible(owner_id: int | None) -> tuple[str, tuple[int, ...]]:
    """SQL that limits `jobs` to the ones an account owns (None = no limit: an admin)."""
    if owner_id is None:
        return "", ()
    return " JOIN job_owners o ON o.job_id = jobs.id AND o.account_id = ?", (owner_id,)


def active_jobs(db: Database, owner_id: int | None = None) -> list[Job]:
    """Everything running or waiting, of every type (the dashboard).

    Running and organizing jobs come first, then the waiting ones in queue order (#85), so the
    dashboard's drag target and the claim order are the same list.
    """
    join, params = _visible(owner_id)
    rows = db.query(
        f"SELECT jobs.* FROM jobs{join} "
        "WHERE jobs.status IN ('queued', 'downloading', 'organizing') "
        "ORDER BY CASE jobs.status WHEN 'downloading' THEN 0 WHEN 'organizing' THEN 1 ELSE 2 END, "
        f"{QUEUE_ORDER_JOBS_SQL}",
        params,
    )
    return [Job.from_row(row) for row in rows]


def recent_finished(
    db: Database,
    limit: int = 20,
    owner_id: int | None = None,
    viewer_id: int | None = None,
    include_dismissed: bool = True,
) -> list[Job]:
    """The newest done, failed and cancelled jobs, by when they last changed.

    `viewer_id` + `include_dismissed=False`: leave out the failed jobs that account dismissed.
    """
    join, params = _visible(owner_id)
    hide, hide_params = _not_dismissed(viewer_id, include_dismissed)
    rows = db.query(
        f"SELECT jobs.* FROM jobs{join} WHERE jobs.status IN ('done', 'failed', 'cancelled'){hide} "
        "ORDER BY jobs.updated_at DESC, jobs.id DESC LIMIT ?",
        (*params, *hide_params, limit),
    )
    return [Job.from_row(row) for row in rows]


def list_jobs(
    db: Database, *, limit: int = 50, status: str | None = None, owner_id: int | None = None
) -> list[Job]:
    """Jobs, newest first (the job list view). `owner_id`: only the jobs this account owns."""
    join, params = _visible(owner_id)
    where, extra = ("", ()) if status is None else (" WHERE jobs.status = ?", (status,))
    rows = db.query(
        f"SELECT jobs.* FROM jobs{join}{where} ORDER BY jobs.id DESC LIMIT ?",
        (*params, *extra, limit),
    )
    return [Job.from_row(row) for row in rows]


def status_counts(
    db: Database, owner_id: int | None = None, viewer_id: int | None = None
) -> dict[str, int]:
    """How many jobs are in each status (zero for the empty ones).

    With `viewer_id`, `failed` leaves out the failed jobs that account dismissed (the input page's
    red "failed: N" line); `dismissed_count` says how many those are.
    """
    join, params = _visible(owner_id)
    hide, hide_params = _not_dismissed(viewer_id, False)
    counts = dict.fromkeys(
        ("queued", "downloading", "organizing", "done", "failed", "cancelled"), 0
    )
    for row in db.query(
        f"SELECT jobs.status AS status, COUNT(*) AS n FROM jobs{join} "
        f"WHERE 1 = 1{hide} GROUP BY jobs.status",
        (*params, *hide_params),
    ):
        counts[row["status"]] = row["n"]
    return counts


def _not_dismissed(viewer_id: int | None, include_dismissed: bool) -> tuple[str, tuple[int, ...]]:
    """SQL (to append to a WHERE) hiding the failed jobs `viewer_id` dismissed."""
    if viewer_id is None or include_dismissed:
        return "", ()
    return (
        " AND NOT (jobs.status = 'failed' AND EXISTS (SELECT 1 FROM job_dismissals d "
        "WHERE d.job_id = jobs.id AND d.account_id = ?))",
        (viewer_id,),
    )


def dismissed_ids(db: Database, viewer_id: int, job_ids: list[int]) -> set[int]:
    """Which of these jobs the account has dismissed."""
    if not job_ids:
        return set()
    marks = ", ".join("?" for _ in job_ids)
    rows = db.query(
        f"SELECT job_id FROM job_dismissals WHERE account_id = ? AND job_id IN ({marks})",
        (viewer_id, *job_ids),
    )
    return {row["job_id"] for row in rows}


def dismissed_count(db: Database, owner_id: int | None, viewer_id: int) -> int:
    """How many failed jobs the account may see and has dismissed."""
    join, params = _visible(owner_id)
    rows = db.query(
        f"SELECT COUNT(*) AS n FROM jobs{join} JOIN job_dismissals d "
        "ON d.job_id = jobs.id AND d.account_id = ? WHERE jobs.status = 'failed'",
        (*params, viewer_id),
    )
    return rows[0]["n"]


def dismiss(db: Database, job_id: int, account_id: int) -> bool:
    """Hide a failed job for this account. False if the job is not `failed` (nothing stored)."""
    with db.transaction() as conn:
        failed = conn.execute(
            "SELECT 1 FROM jobs WHERE id = ? AND status = 'failed'", (job_id,)
        ).fetchone()
        if failed is None:
            return False
        conn.execute(
            "INSERT OR IGNORE INTO job_dismissals (job_id, account_id) VALUES (?, ?)",
            (job_id, account_id),
        )
        return True


def dismiss_for_owners(db: Database, job_id: int) -> int:
    """Hide a failed job for every account that owns it (a subscription's members-only job, #131).

    Returns how many dismissals were newly stored. A job with no owner stays visible to an
    admin, who is the only one who can see it then."""
    with db.transaction() as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO job_dismissals (job_id, account_id) "
            "SELECT ?, account_id FROM job_owners WHERE job_id = ? AND EXISTS "
            "(SELECT 1 FROM jobs WHERE id = ? AND status = 'failed')",
            (job_id, job_id, job_id),
        )
        return cursor.rowcount


def restore(db: Database, job_id: int, account_id: int) -> None:
    """Show a dismissed job again (a no-op when it was not dismissed)."""
    with db.transaction() as conn:
        conn.execute(
            "DELETE FROM job_dismissals WHERE job_id = ? AND account_id = ?", (job_id, account_id)
        )


def dismiss_all_failed(db: Database, owner_id: int | None, account_id: int) -> int:
    """Dismiss every failed job the account may see; returns how many were newly dismissed."""
    join, params = _visible(owner_id)
    with db.transaction() as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO job_dismissals (job_id, account_id) "
            f"SELECT jobs.id, ? FROM jobs{join} WHERE jobs.status = 'failed'",
            (account_id, *params),
        )
        return cursor.rowcount


def get_source(db: Database, job_id: int) -> str | None:
    """The stored source of a job (the magnet link). Only the retry reads it."""
    rows = db.query("SELECT source FROM jobs WHERE id = ?", (job_id,))
    return rows[0]["source"] if rows else None


# --- high priority (#51) -------------------------------------------------------------------


def set_priority(db: Database, job_id: int, high: bool) -> bool:
    """Switch the high-priority flag of an existing job (#85).

    Only a queued or downloading job may change; a finished, failed, cancelled or organizing one
    is left alone (the route answers 409). The conditional UPDATE is the check, so a status that
    changes between the route's read and this write still loses. Returns True when a row changed.
    """
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE jobs SET priority = ? WHERE id = ? AND status IN ('queued', 'downloading')",
            (1 if high else 0, job_id),
        )
        return cursor.rowcount == 1


def high_priority_magnet_hashes(db: Database) -> list[str]:
    """Infohashes of the high-priority magnet jobs that are `downloading` (#70)."""
    rows = db.query(
        "SELECT external_id FROM jobs WHERE type = 'magnet' AND priority > 0 "
        "AND status = 'downloading' ORDER BY id"
    )
    return [row["external_id"] for row in rows]


def set_magnet_transferring(db: Database, value: bool) -> None:
    """Remember whether a high-priority torrent is really transferring (#70).

    The priority manager writes this from what qBittorrent reports; `claim_next_queued` and
    `high_priority_downloading` read it. It lives in `app_state`, so it survives between the
    manager's ticks and is consistent for every worker thread.
    """
    set_state(db, KEY_MAGNET_TRANSFERRING, "1" if value else "0")


def magnet_transferring(db: Database) -> bool:
    """Did the priority manager last see a high-priority torrent transferring data?"""
    return get_state(db, KEY_MAGNET_TRANSFERRING) == "1"


def high_priority_downloading(db: Database) -> bool:
    """Is at least one high-priority job really downloading right now?

    A YouTube or podcast job counts while it is `downloading` (its worker runs it). A magnet
    job counts only while its torrent is actually transferring (#70): paused, queued or
    stalled torrents must not hold the normal queues back.
    """
    return bool(
        db.query(
            "SELECT 1 FROM jobs WHERE priority > 0 AND status = 'downloading' "
            "AND (type <> 'magnet' OR ?) LIMIT 1",
            (1 if magnet_transferring(db) else 0,),
        )
    )


def normal_magnet_hashes(db: Database) -> list[str]:
    """Infohashes of normal magnet jobs that are queued or downloading (the torrents to pause).

    `queued` is included because qBittorrent starts a torrent as soon as the add call returns,
    while the reconciler only later moves the job to `downloading`; holding those back too is
    what keeps a normal torrent from running beside a high-priority download.
    """
    rows = db.query(
        "SELECT external_id FROM jobs WHERE type = 'magnet' AND priority = 0 "
        "AND status IN ('queued', 'downloading')"
    )
    return [row["external_id"] for row in rows]


def app_paused_hashes(db: Database) -> list[str]:
    """The torrents the app itself paused while a high-priority job was downloading."""
    return [row["infohash"] for row in db.query("SELECT infohash FROM priority_paused")]


def oldest_app_pause_at(db: Database) -> str | None:
    """The stored time of the app's oldest pause (for the watchdog comparison, #51)."""
    rows = db.query("SELECT MIN(paused_at) AS at FROM priority_paused")
    return rows[0]["at"] if rows and rows[0]["at"] else None


def remember_app_paused(db: Database, hashes: list[str]) -> None:
    """Remember torrents the app paused, so only those are ever resumed again."""
    if not hashes:
        return
    with db.transaction() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO priority_paused (infohash) VALUES (?)",
            [(value,) for value in hashes],
        )


def forget_app_paused(db: Database, hashes: list[str]) -> None:
    """Drop the record after the app resumed these torrents (or they are gone for good)."""
    if not hashes:
        return
    marks = ", ".join("?" for _ in hashes)
    with db.transaction() as conn:
        conn.execute(f"DELETE FROM priority_paused WHERE infohash IN ({marks})", tuple(hashes))
