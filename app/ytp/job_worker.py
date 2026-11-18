"""The job loop shared by the download workers (issue #75).

The database is the queue: `run` puts jobs that a restart left `downloading` or `organizing`
back to `queued` once, then takes one queued job at a time; `run_one` claims it, processes it
and, if anything escapes, fails it with a readable reason. A failed job never stops the next,
and the worker sleeps until `wake` says a new job arrived.

A subclass sets `job_type`, `label` (the word in the log messages) and `workdir_name` (the
subfolder of `downloads/incomplete/`), adds its own collaborators and then calls
`super().__init__(...)`; it implements `_process` (one job) and `_progress` (the progress hook
its downloader takes).

**Cancelling (issue #128).** `cancel(job_id)` is called by the API after it stored `cancelled`. Each
running job has a `CancelToken` (`_token(job)`); the progress hook of a subclass calls
`token.check()` first, so the download ends with `JobCancelled` at the next chunk. `_process` must
let that exception pass (it is not a failure) and must remove its work folder in a `finally`, as
all three do. `run_one` ends the job's turn quietly: the status is the one the API stored, and
`_fail` cannot overwrite it (its transition only leaves queued/downloading/organizing).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import jobs, workdir
from .cancel import SHUTDOWN, CancelToken, JobCancelled
from .clients.jellyfin import LibraryRefresher
from .config import Settings
from .db import Database
from .jobs import Job

logger = logging.getLogger(__name__)


class QueueWorker:
    job_type: str
    label: str
    workdir_name: str

    def __init__(
        self,
        db: Database,
        settings: Settings,
        refresher: LibraryRefresher,
        *,
        idle_seconds: float = 5.0,
        on_done: Callable[[], None] | None = None,
    ):
        self.db = db
        self.settings = settings
        self.refresher = refresher
        self._on_done = on_done  # e.g. the dashboard's storage sizes (#82)
        self._idle = idle_seconds
        self._wake = threading.Event()
        self.processed = 0
        # Percent of the running download by job id, for the job list (not persisted).
        self.progress: dict[int, int] = {}
        # Size, speed and ETA of the running download by job id, for the dashboard (#38).
        self.details: dict[int, dict[str, int | None]] = {}
        # A stop request for each job that is being processed right now (#128).
        self._tokens: dict[int, CancelToken] = {}
        self._tokens_lock = threading.Lock()
        self._stopping = False  # set by stop_all: a job claimed in that moment stops too (#117)

    def wake(self) -> None:
        """A job was just queued: look now instead of at the next idle check."""
        self._wake.set()

    def stop_all(self, reason: str = SHUTDOWN) -> int:
        """Stop every job this worker is processing right now; returns how many (#117).

        Called at shutdown with `SHUTDOWN`: the progress hook raises `JobCancelled(SHUTDOWN)`,
        `run_one` returns the job to `queued`, and the idle wait is woken so the thread can end.
        A person's cancel goes through `cancel(job_id)` instead and leaves its status alone.
        """
        with self._tokens_lock:
            self._stopping = True
            tokens = list(self._tokens.values())
        for token in tokens:
            token.cancel(reason)
        # The event itself, not `self.wake()`: a test counts wake-ups by replacing `wake` on the
        # instance, and the stop must end the idle wait whatever `wake` has become (#143).
        self._wake.set()
        return len(tokens)

    def cancel(self, job_id: int) -> bool:
        """Stop the job if this worker is processing it right now. Returns whether it was.

        Called from an API thread after the job was stored as `cancelled`. A job that is only
        queued is never claimed again; a job that is not running here is simply not found."""
        with self._tokens_lock:
            token = self._tokens.get(job_id)
        if token is None:
            return False
        token.cancel()
        return True

    def _token(self, job: Job) -> CancelToken:
        """The stop request of a job being processed (a fresh, unregistered one otherwise, so a
        subclass can be driven directly in a test)."""
        with self._tokens_lock:
            return self._tokens.get(job.id) or CancelToken()

    # ------------------------------------------------------------------ the loop

    def run(self, stop: threading.Event) -> None:
        # A hard kill (or a cancel in the middle of it) can leave work folders behind. At start no
        # job is being processed, so the marked folders under incomplete/<kind>/ are waste.
        self._sweep_workdirs()
        requeued = False
        while not stop.is_set():
            try:
                if not requeued:
                    # Inside the guard: a database that is busy or locked at start must not
                    # kill the thread (the API would keep accepting jobs nobody runs, #69).
                    jobs.requeue_interrupted(self.db, self.job_type)
                    requeued = True
                handled = self.run_one()
            except Exception:  # the worker must outlive any bug in one job
                logger.exception("%s worker failed", self.label)
                handled = False
            if not handled:
                self._wake.wait(self._idle)
                self._wake.clear()

    def run_one(self) -> bool:
        """Take the next queued job and finish it (done or failed). False if none."""
        job = jobs.claim_next_queued(self.db, self.job_type)
        if job is None:
            return False
        token = CancelToken()
        with self._tokens_lock:
            self._tokens[job.id] = token
            stopping = self._stopping
        if stopping:
            # A shutdown came between the claim and the registration: this job must not run.
            token.cancel(SHUTDOWN)
        try:
            # A cancel that came between the claim and the registration above found no token:
            # the stored status is the truth, and it is read after the token is visible.
            current = jobs.get_job(self.db, job.id)
            if current is None or current.status == "cancelled":
                token.cancel()
            else:
                token.check()  # a shutdown that raced the registration stops it before it starts
                self._process(job)
        except JobCancelled as exc:
            if exc.reason == SHUTDOWN:
                # The app is stopping (#117): the user did not cancel, so the job goes back to
                # the queue and the next start runs it again.
                jobs.transition(self.db, job.id, "queued", expected=("downloading", "organizing"))
                logger.info("%s job returned to the queue (shutdown)", self.label,
                            extra={"job_id": job.id})  # fmt: skip
            else:
                logger.info("%s job cancelled", self.label, extra={"job_id": job.id})
        except Exception as exc:
            logger.exception("%s job crashed", self.label, extra={"job_id": job.id})
            self._fail(job, f"the download failed: {type(exc).__name__}")
        finally:
            with self._tokens_lock:
                self._tokens.pop(job.id, None)
            self.progress.pop(job.id, None)
            self.details.pop(job.id, None)
        self.processed += 1
        return True

    # ------------------------------------------------------------------ one job

    def _workdir(self, key: str) -> Path:
        return self.settings.downloads_dir / "incomplete" / self.workdir_name / key

    def _sweep_workdirs(self) -> None:
        """Remove the work folders of this kind that an earlier run left (see `run`): only those
        that carry the worker's marker (`ytp.workdir`), because downloads/incomplete/ is
        qBittorrent's temp path too."""
        workdir.sweep(self.settings.downloads_dir / "incomplete" / self.workdir_name)

    def _fail(self, job: Job, reason: str, *, kind: str | None = None) -> bool:
        if not jobs.transition(
            self.db,
            job.id,
            "failed",
            expected=("queued", "downloading", "organizing"),
            error=reason,
            failure_kind=kind,
        ):
            # Someone else ended the job first (a cancel, #128): its status stays as it is.
            logger.info("%s job ended otherwise", self.label, extra={"job_id": job.id})
            return False
        logger.warning("%s job failed", self.label, extra={"job_id": job.id, "reason": reason})
        return True

    def _process(self, job: Job) -> None:
        raise NotImplementedError

    def _progress(self, job: Job) -> Callable[..., Any]:
        raise NotImplementedError
