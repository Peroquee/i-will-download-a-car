"""The job list and the retry action (issue #26).

GET /api/jobs?limit=50&status=failed
    {"jobs": [{"id", "type", "kind", "label", "status", "error", "note", "progress",
               "can_retry", "can_redownload", "can_cancel", "shared", "dismissed",
               "high_priority", "backcatalog", "created_at", "updated_at"}, ...],
     "counts": {"queued": n, "downloading": n, "organizing": n, "done": n, "failed": n,
                "cancelled": n, "dismissed": n}}

    Newest first. `kind` is the library (movies, series, audiobooks, music, youtube), `label` a
    readable name made from the stored metadata, `progress` 0-100 or null when unknown (queued,
    failed, or qBittorrent cannot be asked right now). `note` is a short line about a finished
    job (e.g. files the organizer skipped, #69), null when there is nothing to say. The magnet
    link is never part of the answer. `backcatalog` (#137) is true for a video that a
    back-catalogue run queued: the list says so in a plain note, nothing more. `counts.failed`
    leaves out the failed jobs the asking account dismissed (that is the number the input page
    shows in red); `counts.dismissed` is how many those are.

POST /api/jobs/{id}/retry
    Only for a `failed` or `cancelled` job: it goes back to `queued` and is handed over again (a
    torrent to qBittorrent, a video to the download worker). 200 with the job summary; 404
    unknown job; 409 neither failed nor cancelled; 502/503 as for POST /api/magnet when
    qBittorrent refuses or is unavailable (the job is then `failed` again with that reason).

POST /api/jobs/{id}/redownload                                                   (issue #138)
    Only for a `done` job (the job list's "Download again", after the person confirmed): it goes
    back to `queued` like a retry, is handed over again (a torrent that qBittorrent still has is
    revived and filed again, one that is gone is added again; a video to the download worker), and
    the asking account becomes an owner and sees it again if it had dismissed it. 200 with the job
    summary; 404 for a job the account cannot see (the job list's rule); 409 for a job that is not
    done (a queued or running one is never started a second time). A file that is still in the
    library is left as it is; a deleted one is filed again.

POST /api/jobs/{id}/cancel                                                       (issue #128)
    Stop a `queued` or `downloading` job for good: it ends `cancelled` (not `failed`: no error,
    no alert). A running yt-dlp/ffmpeg, podcast or direct download is stopped and its half-written
    files in the work folder are deleted; a torrent is removed from qBittorrent together with its
    files. Nothing reaches the library. An account cancels the jobs it owns, an admin any job
    (404 for a job the account cannot see). A job with several owners is cancelled for all of them
    (`shared` in the job row says so). Idempotent: cancelling a `cancelled` job answers 200 again.
    409 for `organizing` (already being filed), `done` and `failed`. 200 with the job summary.
    If qBittorrent cannot be reached, the job is cancelled all the same and the reconciler removes
    the torrent as soon as qBittorrent answers (it looks for 24 hours).

PATCH /api/jobs/{id}/priority
    {"high_priority": bool}: switch high priority on an existing job (#85), with exactly the
    behaviour it has when the job was created with it. Only `queued` and `downloading` jobs can
    change (409 otherwise: done, failed, cancelled, organizing, or dismissed); 404 for an unknown
    or foreign job; 422 for a body without a strict boolean. On success the job row in the list's
    shape.

PATCH /api/jobs/{id}/position
    {"position": n}: move a queued job to the 1-based place `n` of the account's queue (#85,
    part B). Only queued jobs can move (409 otherwise); 404 for an unknown or foreign job; 422
    for a position outside 1..queue length. For a magnet job the new place is mirrored into
    qBittorrent's own queue as far as the torrent is there. On success the job row, with its
    `queue_position` (the rank in the account's queue; null for a job that is not queued).
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import accounts, jobs
from .apiutil import (
    TORRENT_URL_PREFIX,
    hand_to_qbittorrent,
    hand_torrent_file_to_qbittorrent,
    parse_torrent_source,
    problem,
    restart_torrent,
    visible_to,
)
from .clients.qbittorrent import QbitClient, QbitError, Torrent
from .direct_jobs import JOB_TYPE as DIRECT_JOB_TYPE
from .jobs import Job
from .podcast_jobs import JOB_TYPE as PODCAST_JOB_TYPE
from .reconciler import remove_cancelled_torrent
from .search.service import UnknownSource
from .submit import queue_job
from .youtube_jobs import JOB_TYPE as YOUTUBE_JOB_TYPE

logger = logging.getLogger(__name__)

STATUSES = ("queued", "downloading", "organizing", "done", "failed", "cancelled")
# The workers that download for the app: one per job type, and the attribute in `app.state`.
WORKER_ATTRIBUTES = {
    YOUTUBE_JOB_TYPE: "youtube_worker",
    PODCAST_JOB_TYPE: "podcast_worker",
    DIRECT_JOB_TYPE: "direct_worker",
}
# The jobs those workers run (a worker thread reports their progress); the rest are torrents,
# whose progress comes from qBittorrent.
OWN_WORK = tuple(WORKER_ATTRIBUTES)
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
PROGRESS_CACHE_SECONDS = 3.0


def worker_for(request: Request, job_type: str):
    """The download worker of a job type, or None for a torrent/unknown type (or no worker)."""
    attribute = WORKER_ATTRIBUTES.get(job_type)
    return getattr(request.app.state, attribute, None) if attribute is not None else None


def _season_tag(meta: dict) -> str:
    """The season part of a series label: `S01-S03`, `S01,S02,S05` or the old `S03E07` (#52)."""
    seasons = meta.get("seasons")
    episode = meta.get("episode")
    if (
        isinstance(seasons, list)
        and seasons
        and all(isinstance(value, int) and not isinstance(value, bool) for value in seasons)
    ):
        ordered = sorted(set(seasons))
        if len(ordered) == 1:
            tag = f"S{ordered[0]:02d}"
            if isinstance(episode, int) and not isinstance(episode, bool):
                tag += f"E{episode:02d}"
            return tag
        if ordered == list(range(ordered[0], ordered[-1] + 1)):
            return f"S{ordered[0]:02d}{chr(0x2013)}S{ordered[-1]:02d}"
        return ",".join(f"S{season:02d}" for season in ordered)
    season = meta.get("season")
    if isinstance(season, int) and not isinstance(season, bool):
        tag = f"S{season:02d}"
        if isinstance(episode, int) and not isinstance(episode, bool):
            tag += f"E{episode:02d}"
        return tag
    return ""


def job_label(job: Job) -> str:
    """A readable name from the stored metadata; never raises on odd or old data."""
    meta = job.metadata
    kind = meta.get("type")

    def text(key: str) -> str:
        value = meta.get(key)
        return value if isinstance(value, str) else ""

    if kind == "movies":
        label = f"{text('title')} ({meta.get('year')})" if meta.get("year") else text("title")
    elif kind == "series":
        tag = _season_tag(meta)
        label = f"{text('title')} {tag}" if tag else text("title")
    elif kind == "audiobooks":
        label = f"{text('author')} - {text('title')}"
    elif kind == "music":
        label = f"{text('artist')} - {text('album')}"
    elif kind == "youtube":
        label = f"{text('channel')} - {text('title')}"
    elif kind == "podcast":
        label = f"{text('podcast')} - {text('title')}"
    elif kind == "direct":
        # A direct series download is one episode of the show: without the S01E03 the jobs of a
        # whole season all read the same (#101).
        tag = _season_tag(meta) if meta.get("target") == "series" else ""
        label = f"Direct - {text('title')} {tag}"
        if text("episode_title"):  # a Mediathek subscription's episode (#154)
            label = f"{label.strip()} - {text('episode_title')}"
    else:
        label = ""
    label = label.strip(" -")
    return label or f"{job.type} {job.external_id}"


class TorrentProgress:
    """Progress of torrents by infohash, from one qBittorrent call cached for a few seconds.

    The page polls every few seconds; this keeps that from turning into a qBittorrent call per
    poll and per viewer. A failure gives an empty answer (progress unknown), never an error.

    **No reader ever waits for qBittorrent (#70).** One caller refreshes while holding the
    lock; every other caller gets the cached values immediately (empty before the first
    answer). qBittorrent can take ten seconds or more to answer, and blocking the shared
    `to_thread` pool on it would stall the whole API. The cache dicts are replaced as a whole,
    never changed in place, so reading one without the lock is safe.
    """

    def __init__(self, client: QbitClient | None, ttl: float = PROGRESS_CACHE_SECONDS):
        self._client = client
        self._ttl = ttl
        self._lock = threading.Lock()
        self._fetched_at = float("-inf")
        self._values: dict[str, int] = {}
        self._torrents: dict[str, Torrent] = {}

    def _refresh(self) -> None:
        if time.monotonic() - self._fetched_at < self._ttl:
            return
        try:
            torrents = self._client.list_torrents()  # type: ignore[union-attr]
            self._torrents = {t.hash.lower(): t for t in torrents}
            self._values = {h: int(t.progress * 100) for h, t in self._torrents.items()}
        except QbitError as exc:
            logger.info("torrent progress unavailable", extra={"error": str(exc)})
            self._values = {}
            self._torrents = {}
        self._fetched_at = time.monotonic()

    def _maybe_refresh(self) -> None:
        """Refresh if nobody else is: a reader must never wait for qBittorrent (#70)."""
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._refresh()
        finally:
            self._lock.release()

    def get(self) -> dict[str, int]:
        if self._client is None:
            return {}
        self._maybe_refresh()
        return self._values

    def details(self) -> dict[str, Torrent]:
        """The torrents themselves (size, speed, ETA) from the same cached call (#38)."""
        if self._client is None:
            return {}
        self._maybe_refresh()
        return self._torrents


def job_progress(job: Job, torrents: dict[str, int], own_progress: dict[int, int]) -> int | None:
    if job.status in ("done", "organizing"):
        return 100
    if job.status != "downloading":
        return None
    if job.type in OWN_WORK:
        return own_progress.get(job.id)  # the workers' progress, by job id (one dict for all)
    return torrents.get(job.external_id.lower())


def summarize(
    job: Job,
    torrents: dict[str, int],
    own_progress: dict[int, int],
    dismissed: bool = False,
    queue_position: int | None = None,
    shared: bool = False,
) -> dict[str, Any]:
    return {
        "id": job.id,
        "type": job.type,
        "kind": job.metadata.get("type"),
        "label": job_label(job),
        "status": job.status,
        "error": job.error,
        "note": job.note,
        "progress": job_progress(job, torrents, own_progress),
        "can_retry": job.status in jobs.RESTARTABLE,
        "can_redownload": jobs.can_redownload(job),
        "can_cancel": job.status in jobs.CANCELLABLE,
        "shared": shared,
        "dismissed": dismissed,
        "high_priority": job.priority > 0,
        "backcatalog": job.backcatalog_run_id is not None or bool(job.metadata.get("backcatalog")),
        "queue_position": queue_position,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


def _db_or_503(request: Request):
    db = request.app.state.db
    if db is None:
        return None, problem(503, "the database is not available")
    return db, None


async def list_jobs(request: Request, limit: int = DEFAULT_LIMIT, status: str | None = None):
    db, failure = _db_or_503(request)
    if failure is not None:
        return failure
    if status is not None and status not in STATUSES:
        return problem(422, f"status must be one of: {', '.join(STATUSES)}")
    limit = max(1, min(limit, MAX_LIMIT))
    owner = visible_to(request)
    rows = await asyncio.to_thread(jobs.list_jobs, db, limit=limit, status=status, owner_id=owner)
    viewer = request.state.account.id
    counts = await asyncio.to_thread(jobs.status_counts, db, owner, viewer)
    counts["dismissed"] = await asyncio.to_thread(jobs.dismissed_count, db, owner, viewer)
    hidden = await asyncio.to_thread(jobs.dismissed_ids, db, viewer, [j.id for j in rows])
    ranks = await asyncio.to_thread(jobs.queue_ranks, db, owner)
    shared = await asyncio.to_thread(accounts.shared_job_ids, db, [j.id for j in rows])
    torrents: dict[str, int] = {}
    if any(j.status == "downloading" and j.type not in OWN_WORK for j in rows):
        torrents = await asyncio.to_thread(request.app.state.torrent_progress.get)
    own_progress: dict[int, int] = {}
    for attribute in WORKER_ATTRIBUTES.values():
        other = getattr(request.app.state, attribute, None)
        if other is not None:
            own_progress.update(other.progress)
    return {
        "jobs": [
            summarize(j, torrents, own_progress, j.id in hidden, ranks.get(j.id), j.id in shared)
            for j in rows
        ],
        "counts": counts,
    }


async def retry_job(job_id: int, request: Request):
    """POST /api/jobs/{id}/retry: queue a failed or cancelled job again."""
    return await _restart(request, job_id, jobs.RESTARTABLE, redownload=False)


async def redownload_job(job_id: int, request: Request):
    """POST /api/jobs/{id}/redownload: queue a finished job again (#138).

    The job list's "Download again", after the person confirmed. Visibility is the job list's:
    a job the account cannot see is a 404, never a 403. The same restart as a retry (one function
    for both), except that the stored metadata loses what made the job "automatic" (a
    subscription's or a back catalogue's), because a person asked for this one. The file filing
    rules are untouched: a file that is still there is left as it is, a deleted one is filed again.
    """
    return await _restart(request, job_id, jobs.REDOWNLOADABLE, redownload=True)


def _submit(request: Request, submit, redownload: bool):
    """The submit of a restart. A download again (#138) is the person's new request like a submit
    from the forms: the account becomes an owner, sees the job again, and it is logged. A retry
    stays what it was (the retrying account is not added as an owner)."""
    if not redownload:
        return submit()
    return queue_job(
        request.app.state.db, request.state.account.id, submit, event="job downloaded again"
    )


async def _restart(request: Request, job_id: int, allowed: tuple[str, ...], *, redownload: bool):
    job, failure = await _own_job(request, job_id)
    if failure is not None:
        return failure
    db = request.app.state.db
    what = (
        "a finished job can be downloaded again"
        if redownload
        else ("only a failed or cancelled job can be retried")
    )
    if job.status not in allowed:
        return problem(409, "only " + what if redownload else what, job.id)
    metadata = dict(job.metadata)
    if job.type == YOUTUBE_JOB_TYPE:
        # A retry is a manual attempt now: a members-only failure is no longer the
        # subscription's expected case, so it stays visible to the person who retried (#131).
        metadata.pop("from_subscription", None)
    if redownload:
        # A person asked for this one: no longer a throttled back-catalogue job (#137, #138).
        metadata.pop("backcatalog", None)
        metadata.pop("from_subscription", None)
    metadata_json = json.dumps(metadata)
    # The download queues look the same from here; only the worker is different (#75).
    if job.type in OWN_WORK:
        worker = worker_for(request, job.type)
        if worker is None:
            return problem(503, "the download worker is not running", job.id)
        queued, outcome = await asyncio.to_thread(
            _submit,
            request,
            lambda: jobs.submit_job(
                db, job.type, job.external_id, metadata_json, redownload=redownload
            ),
            redownload,
        )
        if outcome != "requeued":
            return problem(409, what, job.id)
        worker.wake()
        return summarize(queued, {}, {})
    if job.type != "magnet":
        return problem(409, "this kind of job cannot be retried", job.id)
    qbit = request.app.state.qbit
    if qbit is None:
        return problem(503, "qBittorrent is not configured", job.id)
    source = await asyncio.to_thread(jobs.get_source, db, job.id)
    if (
        source is not None
        and source.startswith(TORRENT_URL_PREFIX)
        and request.app.state.fetcher is None
    ):
        # Do not requeue a job we cannot hand to qBittorrent: it would sit in the queue forever.
        return problem(503, "the fetcher is not available; see /health", job.id)
    allow_host = None
    if source is not None and source.startswith(TORRENT_URL_PREFIX):
        # The stored address is not trusted for being stored (#114): the source's host rule applies
        # again, to it and to every redirect, and a source that is gone fails the retry (the job
        # stays failed, nothing is queued).
        allow_host, failure = _torrent_file_host_rule(request, source)
        if failure is not None:
            return problem(failure[0], failure[1], job.id)
    magnet = source or f"magnet:?xt=urn:btih:{job.external_id}"
    queued, outcome = await asyncio.to_thread(
        _submit,
        request,
        lambda: jobs.submit_magnet_job(db, job.external_id, metadata_json, redownload=redownload),
        redownload,
    )
    if outcome != "requeued":
        return problem(409, what, job.id)
    category = str(job.metadata.get("type", ""))

    async def add() -> JSONResponse | None:
        if source is not None and source.startswith(TORRENT_URL_PREFIX):
            # A torrent that came as a .torrent file from a search source (#90): fetch it again.
            return await hand_torrent_file_to_qbittorrent(
                db,
                qbit,
                request.app.state.fetcher,
                queued,
                parse_torrent_source(source)[1],
                category,
                allow_host=allow_host,
            )
        return await hand_to_qbittorrent(db, qbit, queued, magnet, category)

    answer = await restart_torrent(qbit, queued, add)
    if answer is not None:
        return answer
    return summarize(queued, {}, {})


def _torrent_file_host_rule(request: Request, source: str):
    """(allow_host, None) for the stored `torrent-url:` value of a job, else (None, (status, text)).

    A job made since #114 names its source: that source's `allowed_hosts` rule applies. An older
    job has only the address: the rule is then "a host that any registered source with torrent
    downloads allows", which is still a host rule (the address was checked against its source when
    the job was made, and the source is not recorded)."""
    search = request.app.state.search
    if search is None:
        return None, (503, "the search sources are not available; see /health")
    name, _ = parse_torrent_source(source)
    if name is not None:
        try:
            return search.spec(name).allows_host, None
        except UnknownSource:
            return None, (
                409,
                f"the search source {name} of this job no longer exists; search for it again",
            )
    specs = [search.spec(each) for each in search.names if "torrent" in search.spec(each).kinds]
    if not specs:
        return None, (409, "no search source hands out torrents any more; search for it again")
    return (lambda host: any(spec.allows_host(host) for spec in specs)), None


async def _own_job(request: Request, job_id: int):
    """(job, None) if the asking account may see the job, else (None, the 404/503 answer)."""
    db, failure = _db_or_503(request)
    if failure is not None:
        return None, failure
    job = await asyncio.to_thread(jobs.get_job, db, job_id)
    owner = visible_to(request)
    if job is None:
        return None, problem(404, "no such job")
    if owner is not None and not await asyncio.to_thread(accounts.owns_job, db, job_id, owner):
        return None, problem(404, "no such job")
    return job, None


async def cancel_job(job_id: int, request: Request):
    """POST /api/jobs/{id}/cancel: stop a waiting or downloading job for good (#128).

    The order matters. First the database: `jobs.cancel` is a compare-and-set from queued or
    downloading to cancelled, so a double click, or a download that ends at the same moment, has
    exactly one winner and the worker's own transitions (to organizing, done, failed) can no longer
    succeed. Only the winner stops the work: the worker that runs the job (its token ends yt-dlp,
    ffmpeg or the fetch, and the work folder goes), or the torrent in qBittorrent.
    """
    job, failure = await _own_job(request, job_id)
    if failure is not None:
        return failure
    state = request.app.state
    db = state.db
    if not await asyncio.to_thread(jobs.cancel, db, job_id):
        current = await asyncio.to_thread(jobs.get_job, db, job_id)
        if current is not None and current.status == "cancelled":
            return summarize(current, {}, {})  # a second click: it is cancelled, which is the aim
        return problem(409, "only a waiting or downloading job can be cancelled", job.id)
    logger.info("job cancelled", extra={"job_id": job.id, "type": job.type})
    if job.type == "magnet":
        await _remove_torrent(request, job)
    else:
        worker = worker_for(request, job.type)
        if worker is not None:
            await asyncio.to_thread(worker.cancel, job.id)
    cancelled = await asyncio.to_thread(jobs.get_job, db, job_id)
    return summarize(cancelled or job, {}, {})


async def _remove_torrent(request: Request, job: Job) -> None:
    """Take the cancelled job's torrent out of qBittorrent, with its files (#128).

    Failing here does not undo the cancel: the reconciler finds the torrent of a recently
    cancelled job at its next run and removes it then."""
    qbit = request.app.state.qbit
    if qbit is None:
        return
    try:
        await asyncio.to_thread(
            remove_cancelled_torrent,
            qbit,
            job.external_id,
            request.app.state.settings.downloads_dir,
        )
    except QbitError as exc:
        logger.warning(
            "could not remove the torrent of a cancelled job now; the reconciler will",
            extra={"job_id": job.id, "error": str(exc)},
        )


class PriorityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    high_priority: StrictBool


async def set_job_priority(job_id: int, body: PriorityRequest, request: Request):
    """PATCH /api/jobs/{id}/priority: switch high priority on an existing job (#85).

    Nothing more is done here: the priority manager notices the new flag on its next tick (it
    reads the jobs table each time) and holds or resumes the normal torrents; the queue's
    `claim_next_queued` sees it as well. A running yt-dlp or podcast job is never cancelled.
    """
    job, failure = await _own_job(request, job_id)
    if failure is not None:
        return failure
    db = request.app.state.db
    changed = await asyncio.to_thread(jobs.set_priority, db, job_id, body.high_priority)
    if not changed:
        # Done, failed, organizing, cancelled or dismissed: the job's priority is history.
        return problem(409, "only a queued or downloading job can change its priority", job.id)
    updated = await asyncio.to_thread(jobs.get_job, db, job_id)
    if body.high_priority:  # let an idle download worker take the now-preferred job
        worker = worker_for(request, updated.type)
        if worker is not None:
            worker.wake()
    return summarize(updated, {}, {})


class PositionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: StrictInt = Field(ge=1)


async def set_job_position(job_id: int, body: PositionRequest, request: Request):
    """PATCH /api/jobs/{id}/position: move a queued job in the queue (#85, part B).

    The stored positions are global and every queued row is renumbered, so the claim order,
    the dashboard and qBittorrent (best effort) show the same order. A worker of the job's type
    is woken when the job moved, in case it was idle with this job still waiting.
    """
    job, failure = await _own_job(request, job_id)
    if failure is not None:
        return failure
    db = request.app.state.db
    owner = visible_to(request)
    if job.status != "queued":
        return problem(409, "only a queued job can change its position", job.id)
    length = await asyncio.to_thread(jobs.queue_length, db, owner)
    if body.position > length:
        return problem(422, f"position must be between 1 and {length}")
    before = await asyncio.to_thread(jobs.queue_order, db, None)
    moved = await asyncio.to_thread(jobs.move_in_queue, db, job_id, body.position, owner)
    if moved is None:  # its status changed while we looked at it
        return problem(409, "only a queued job can change its position", job.id)
    after = await asyncio.to_thread(jobs.queue_order, db, None)
    await _mirror_queue_position(request, moved, before, after)
    worker = worker_for(request, moved.type)
    if worker is not None:
        worker.wake()
    ranks = await asyncio.to_thread(jobs.queue_ranks, db, owner)
    return summarize(moved, {}, {}, queue_position=ranks.get(moved.id))


async def _mirror_queue_position(
    request: Request, job: Job, before: list[Job], after: list[Job]
) -> None:
    """Mirror a magnet job's new place into qBittorrent's own queue (#85).

    Best effort: qBittorrent may be unreachable (the VPN reconnects) or may not hold the
    torrent any more; the app's queue is authoritative and the request still succeeds. Only
    the moved torrent is moved, by as many places as it travelled among the app's queued
    magnets; top/bottom are used when it becomes first/last. A torrent qBittorrent does not
    have, or that has already finished, is left alone.
    """
    qbit = request.app.state.qbit
    if qbit is None or job.type != "magnet":
        return
    old_order = [queued.id for queued in before if queued.type == "magnet"]
    new_order = [queued.id for queued in after if queued.type == "magnet"]
    if job.id not in old_order or job.id not in new_order:
        return
    old_index, new_index = old_order.index(job.id), new_order.index(job.id)
    delta = new_index - old_index
    if delta == 0:
        return
    infohash = job.external_id.lower()
    try:
        torrents = await asyncio.to_thread(qbit.list_torrents, hashes=[infohash])
        if not torrents or torrents[0].finished:
            return
        if new_index == 0:
            await asyncio.to_thread(qbit.move_torrents, [infohash], "top")
        elif new_index == len(new_order) - 1:
            await asyncio.to_thread(qbit.move_torrents, [infohash], "bottom")
        else:
            move = "up" if delta < 0 else "down"
            for _ in range(abs(delta)):
                await asyncio.to_thread(qbit.move_torrents, [infohash], move)
    except QbitError as exc:
        logger.warning(
            "could not mirror the queue position to qBittorrent",
            extra={"job_id": job.id, "error": str(exc)},
        )


async def dismiss_job(job_id: int, request: Request):
    job, failure = await _own_job(request, job_id)
    if failure is not None:
        return failure
    stored = await asyncio.to_thread(
        jobs.dismiss, request.app.state.db, job_id, request.state.account.id
    )
    if not stored:
        return problem(409, "only a failed job can be dismissed", job.id)
    return {"id": job_id, "dismissed": True}


async def restore_job(job_id: int, request: Request):
    _, failure = await _own_job(request, job_id)
    if failure is not None:
        return failure
    await asyncio.to_thread(jobs.restore, request.app.state.db, job_id, request.state.account.id)
    return {"id": job_id, "dismissed": False}


async def dismiss_failed(request: Request):
    db, failure = _db_or_503(request)
    if failure is not None:
        return failure
    count = await asyncio.to_thread(
        jobs.dismiss_all_failed, db, visible_to(request), request.state.account.id
    )
    return {"dismissed": count}


def register(app: FastAPI) -> None:
    app.add_api_route("/api/jobs", list_jobs, methods=["GET"])
    app.add_api_route("/api/jobs/dismiss-failed", dismiss_failed, methods=["POST"])
    app.add_api_route("/api/jobs/{job_id}/dismiss", dismiss_job, methods=["POST"])
    app.add_api_route("/api/jobs/{job_id}/dismiss", restore_job, methods=["DELETE"])
    app.add_api_route("/api/jobs/{job_id}/retry", retry_job, methods=["POST"])
    app.add_api_route("/api/jobs/{job_id}/redownload", redownload_job, methods=["POST"])
    app.add_api_route("/api/jobs/{job_id}/cancel", cancel_job, methods=["POST"])
    app.add_api_route("/api/jobs/{job_id}/priority", set_job_priority, methods=["PATCH"])
    app.add_api_route("/api/jobs/{job_id}/position", set_job_position, methods=["PATCH"])
