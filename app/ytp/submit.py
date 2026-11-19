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
    A requeued job (a retry, or a finished one downloaded again, #138) also shows again for the
    asking account if it had dismissed it.
    The log line carries the job id, the outcome and `details` (never a magnet link: it can
    carry tracker URLs with a private passkey).
    """
    job, outcome = submit()
    accounts.add_job_owner(db, job.id, account_id)
    if outcome == "requeued":
        # The person who started it again wants to see it again (#138): their dismissal goes.
        jobs.restore(db, job.id, account_id)
    logger.info(event, extra={"job_id": job.id, "outcome": outcome, **(details or {})})
    if outcome != "duplicate" and wake is not None:
        wake()
    return job, outcome


def duplicate_fields(job: jobs.Job) -> dict[str, Any]:
    """The part of every "already in the system" answer (#138): `duplicate` and, when the job is
    finished, `can_redownload`, the same field name on every route that submits a download. The
    client asks the person and repeats the request with `"redownload": true`."""
    return {"duplicate": True, "can_redownload": jobs.can_redownload(job)}
