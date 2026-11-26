"""Push messages for finished and failed downloads (issue #153), through the owner's ntfy server.

`JobNotifier.run_once` runs every 15 seconds next to the alert monitor. It looks for jobs that
reached `done` or `failed` since its cursor, waits until a burst of them is over, and hands ONE
message to `ytp.alerts.Alerter` (the same sender as the VPN watchdog's alerts).

* **Detection** is a cursor in `app_state` (`notify.cursor`, "<updated_at>|<job id>"), the way the
  monitor finds failed jobs. No new table, no hook in the five places that finish a job. The
  cursor moves only when the events were handed to the sender, so a restart inside a quiet window
  loses nothing. A job that is downloaded again and ends `done` again is a new event.
* **Bundling is a debounce:** pending events are sent once the newest one is `QUIET_SECONDS`
  old, and at the latest `MAX_WAIT_SECONDS` after the oldest one. A back catalogue that finishes
  videos for hours therefore gives one message every ten minutes, never one per video.
* **Nothing is sent while it is off** (no `NOTIFY_URL`, or the admin chose "off"), and nothing from
  before it was switched on: while off, the cursor is cleared, and the first look after it was
  switched on starts at "now".
* **What is not announced:** the failures the alert log skips as expected (`members`, and the
  failed videos of a back-catalogue run; `monitor.expected_failure`). They stay in the app.
* **Content:** counts in the title, up to `MAX_TITLES` job names per kind in the body (our own
  server, so names are fine), the reason of a failure, and a link to the job list. Texts in
  German or English (`NOTIFY_LANGUAGE`). The title is plain ASCII: an HTTP header is not UTF-8.
  Failures use priority `high` (not `urgent`: a failed download is no reason to break through
  do-not-disturb).
* **Secrets:** this module never sees the URL or the token, only the `Alerter`, which logs the
  host and nothing else.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from . import alertlog, jobs
from .alerts import Alert, Alerter
from .db import Database, get_state, set_state
from .jobs_api import job_label
from .monitor import expected_failure
from .state_keys import NOTIFY_CURSOR, NOTIFY_EVENTS
from .timeutil import now_text, parse_time_or_none

logger = logging.getLogger(__name__)

NOTIFY_JOB_ID = "job-notifier"
NOTIFY_SECONDS = 15
QUIET_SECONDS = 120  # a burst is over when nothing new finished for this long
MAX_WAIT_SECONDS = 600  # ... but nothing waits longer than this after the first one
MAX_ROWS = 500  # events read per look; the rest is sent by the next look
MAX_TITLES = 8  # job names per kind in one message
MAX_NAME = 80
MAX_REASON = 120
TEST_PAUSE_SECONDS = 10  # the settings page's test button is not a machine gun

EVENT_CHOICES = ("both", "done", "failed", "off")
DEFAULT_EVENTS = "both"
LANGUAGES = ("de", "en")

_TEXTS = {
    "de": {
        "done_one": "1 Download fertig",
        "done_many": "{n} Downloads fertig",
        "failed_one": "1 Download fehlgeschlagen",
        "failed_many": "{n} Downloads fehlgeschlagen",
        "mixed": "{done} fertig, {failed} fehlgeschlagen",
        "head_failed": "Fehlgeschlagen:",
        "head_done": "Fertig:",
        "more": "... und {n} weitere",
        "no_reason": "kein Grund gespeichert",
        "test_title": "Test-Mitteilung",
        "test_body": "Wenn du das liest, kommen die Mitteilungen von youtube-premium an.",
    },
    "en": {
        "done_one": "1 download finished",
        "done_many": "{n} downloads finished",
        "failed_one": "1 download failed",
        "failed_many": "{n} downloads failed",
        "mixed": "{done} finished, {failed} failed",
        "head_failed": "Failed:",
        "head_done": "Finished:",
        "more": "... and {n} more",
        "no_reason": "no reason was recorded",
        "test_title": "Test notification",
        "test_body": "If you can read this, notifications from youtube-premium arrive.",
    },
}


def _clean(value: object, limit: int) -> str:
    """One printable line without addresses, cut to `limit` characters."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value))
    text = alertlog.redact(" ".join(text.split()))
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


class JobNotifier:
    def __init__(
        self,
        db: Database,
        alerter: Alerter | None,
        *,
        link_base: str = "",
        language: str = "de",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.db = db
        self.alerter = alerter
        self.link_base = link_base.rstrip("/")
        self.language = language if language in LANGUAGES else "de"
        self._now = now
        self._monotonic = monotonic
        self._test_at = float("-inf")
        self._test_lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return self.alerter is not None

    @property
    def host(self) -> str | None:
        """The name of the server (never the address path or the token), for the settings page."""
        return self.alerter.host if self.alerter is not None else None

    # ------------------------------------------------------------------ the admin's choice

    def events(self) -> str:
        stored = get_state(self.db, NOTIFY_EVENTS)
        return stored if stored in EVENT_CHOICES else DEFAULT_EVENTS

    def set_events(self, value: str) -> None:
        if value not in EVENT_CHOICES:
            raise ValueError(f"events must be one of {', '.join(EVENT_CHOICES)}")
        set_state(self.db, NOTIFY_EVENTS, value)

    # ------------------------------------------------------------------ the test button

    def test_wait(self) -> float:
        """Seconds until the next test message may be sent (0 = now)."""
        return max(0.0, TEST_PAUSE_SECONDS - (self._monotonic() - self._test_at))

    def send_test(self) -> str | None:
        """Send one test message now. None = delivered; else the name of what went wrong."""
        if self.alerter is None:
            return "not configured"
        with self._test_lock:
            self._test_at = self._monotonic()
        text = _TEXTS[self.language]
        alert = Alert(
            "test",
            text["test_title"],
            text["test_body"],
            now_text(self._now()),
            priority="default",
            tags="white_check_mark",
            click=self._link(),
        )
        error = self.alerter.send_now(alert)
        if error is not None:
            logger.warning(
                "the test notification was not delivered",
                extra={"host": self.alerter.host, "error": error},
            )
        return error

    # ------------------------------------------------------------------ the scheduled look

    def run_once(self) -> None:
        """Never raises: a notification problem must not disturb the scheduler."""
        try:
            self._look()
        except sqlite3.ProgrammingError:  # the app is stopping and closed the database
            return
        except Exception:
            logger.exception("looking for jobs to announce failed")

    def _look(self) -> None:
        events = self.events()
        if self.alerter is None or events == "off":
            if get_state(self.db, NOTIFY_CURSOR):
                set_state(self.db, NOTIFY_CURSOR, "")  # switched on later: start from then
            return
        now = self._now()
        stamp, job_id = self._cursor()
        if stamp is None:
            set_state(self.db, NOTIFY_CURSOR, f"{now_text(now)}|0")
            return
        rows = self.db.query(
            "SELECT * FROM jobs WHERE status IN ('done', 'failed') "
            "AND (updated_at > ? OR (updated_at = ? AND id > ?)) "
            "ORDER BY updated_at, id LIMIT ?",
            (stamp, stamp, job_id, MAX_ROWS),
        )
        if not rows:
            return
        newest = parse_time_or_none(rows[-1]["updated_at"])
        oldest = parse_time_or_none(rows[0]["updated_at"])
        if newest is None or oldest is None:
            logger.error("a job has an unreadable time; the notifier skips ahead")
            self._advance(rows)
            return
        quiet = (now - newest).total_seconds() >= QUIET_SECONDS
        waited_long = (now - oldest).total_seconds() >= MAX_WAIT_SECONDS
        if not (quiet or waited_long):
            return
        done: list[jobs.Job] = []
        failed: list[jobs.Job] = []
        for row in rows:
            job = jobs.Job.from_row(row)
            if job.status == "done" and events in ("both", "done"):
                done.append(job)
            elif (
                job.status == "failed"
                and events in ("both", "failed")
                and not expected_failure(job)
            ):
                failed.append(job)
        if done or failed:
            self.alerter.notify(self._message(done, failed, now))
        self._advance(rows)

    def _cursor(self) -> tuple[str | None, int]:
        value = get_state(self.db, NOTIFY_CURSOR)
        if not value:
            return None, 0
        stamp, _, raw_id = value.rpartition("|")
        if not stamp or not raw_id.isdigit() or parse_time_or_none(stamp) is None:
            return None, 0  # unreadable: start again from now rather than announce everything
        return stamp, int(raw_id)

    def _advance(self, rows: list[sqlite3.Row]) -> None:
        last = rows[-1]
        set_state(self.db, NOTIFY_CURSOR, f"{last['updated_at']}|{last['id']}")

    # ------------------------------------------------------------------ the text

    def _link(self) -> str:
        return f"{self.link_base}/dashboard" if self.link_base else ""

    def _lines(self, entries: list[str], text: dict[str, str]) -> list[str]:
        lines = [f"- {entry}" for entry in entries[:MAX_TITLES]]
        if len(entries) > MAX_TITLES:
            lines.append(text["more"].format(n=len(entries) - MAX_TITLES))
        return lines

    def _message(self, done: list[jobs.Job], failed: list[jobs.Job], now: datetime) -> Alert:
        text = _TEXTS[self.language]
        if done and failed:
            title = text["mixed"].format(done=len(done), failed=len(failed))
        elif failed:
            title = text["failed_one" if len(failed) == 1 else "failed_many"].format(n=len(failed))
        else:
            title = text["done_one" if len(done) == 1 else "done_many"].format(n=len(done))
        failed_entries = [
            f"{_clean(job_label(job), MAX_NAME)}: "
            f"{_clean(job.error, MAX_REASON) if job.error else text['no_reason']}"
            for job in failed
        ]
        done_entries = [_clean(job_label(job), MAX_NAME) for job in done]
        body: list[str] = []
        if failed_entries:
            if done_entries:
                body.append(text["head_failed"])
            body += self._lines(failed_entries, text)
        if done_entries:
            if failed_entries:
                body.append(text["head_done"])
            body += self._lines(done_entries, text)
        return Alert(
            "jobs",
            title,
            "\n".join(body),
            now_text(now),
            priority="high" if failed else "default",
            tags="warning" if failed else "white_check_mark",
            click=self._link(),
        )
