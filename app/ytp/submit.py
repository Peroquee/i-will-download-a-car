"""Queueing one download: submit, owner, wake and log (issue #119).

Every route that starts a download repeats these steps. The caller keeps its own answer shape
and its own handoff (qBittorrent, a worker); only the steps that are the same everywhere live
here.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from . import accounts, jobs
from .db import Database

logger = logging.getLogger(__name__)


def queue_job(
    db: Database,
    account_id: int,
    submit: Callable[[], tuple[jobs.Job, jobs.Outcome]],
    *,
    event: str,
    details: dict[str, Any] | None = None,
    wake: Callable[[], None] | None = None,
) -> tuple[jobs.Job, jobs.Outcome]:
    """Submit a job, add the asking account as an owner, wake its worker and log the outcome.

    `wake` is called for a new (or requeued) job, never for a duplicate: nothing new started.
    The log line carries the job id, the outcome and `details` (never a magnet link: it can
    carry tracker URLs with a private passkey).
    """
    job, outcome = submit()
    accounts.add_job_owner(db, job.id, account_id)
    logger.info(event, extra={"job_id": job.id, "outcome": outcome, **(details or {})})
    if outcome != "duplicate" and wake is not None:
        wake()
    return job, outcome
