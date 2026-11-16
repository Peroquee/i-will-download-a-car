"""Stopping the workers at shutdown (#117): the job goes back to `queued`, not `cancelled`."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from tests.helpers.app import make_settings, started_client
from ytp import jobs
from ytp.db import Database
from ytp.job_worker import QueueWorker


class WaitingWorker(QueueWorker):
    """A worker whose one job blocks until its CancelToken is cancelled (a download in progress)."""

    job_type = "direct"
    label = "direct"
    workdir_name = "direct"

    def __init__(self, db: Database, settings, started: threading.Event):
        super().__init__(db, settings, None, idle_seconds=60.0)
        self._started = started

    def _process(self, job) -> None:
        self._started.set()
        token = self._token(job)
        while not token.cancelled:
            time.sleep(0.01)
        token.check()  # raises JobCancelled(reason=SHUTDOWN)

    def _progress(self, job):  # the queue loop does not call it in this test
        raise NotImplementedError


def queued_job(db: Database) -> int:
    job, outcome = jobs.submit_job(db, "direct", "direct-key", "{}")
    assert outcome == "created"
    return job.id


def status_of(db: Database, job_id: int) -> tuple[str, str | None]:
    row = db.query("SELECT status, error FROM jobs WHERE id = ?", (job_id,))[0]
    return row["status"], row["error"]


def test_a_worker_stopped_by_the_shutdown_puts_the_job_back_to_queued(tmp_path: Path):
    db = Database.open(tmp_path / "app.db")
    try:
        job_id = queued_job(db)
        started = threading.Event()
        worker = WaitingWorker(db, make_settings(tmp_path), started)
        stop = threading.Event()
        thread = threading.Thread(target=worker.run, args=(stop,), daemon=True)
        thread.start()
        assert started.wait(5.0), "the worker never claimed the job"
        assert status_of(db, job_id)[0] == "downloading"

        stop.set()
        assert worker.stop_all() == 1, "the running job's token was cancelled"
        thread.join(5.0)

        assert not thread.is_alive()
        assert status_of(db, job_id) == ("queued", None), "a shutdown is not a cancel or a failure"
    finally:
        db.close()


def test_the_app_shutdown_stops_and_joins_its_workers(tmp_path: Path):
    """Without the wake an idle worker sleeps up to five seconds; the database is closed under
    it. A download in progress must get a SHUTDOWN token, not a user cancel (#117)."""
    client = started_client(tmp_path)
    threads = [
        client.app.state.youtube_worker_thread,
        client.app.state.podcast_worker_thread,
        client.app.state.direct_worker_thread,
    ]
    assert all(thread is not None and thread.is_alive() for thread in threads)
    client.__exit__(None, None, None)
    assert all(not thread.is_alive() for thread in threads)
