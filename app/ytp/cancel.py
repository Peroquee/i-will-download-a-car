"""Stopping one running download (issue #128).

The API marks a job `cancelled` in the database (a compare-and-set, see `jobs.cancel`) and then
tells the worker that runs it. The worker owns one `CancelToken` per running job:

* the job's progress hook calls `token.check()` on every chunk, which raises `JobCancelled` and so
  ends yt-dlp or the fetch at the next chunk;
* a helper program (yt-dlp's ffmpeg merge) is registered with `token.kills(...)` while it runs, so
  the cancellation does not wait for it to finish.

`JobCancelled` is not a failure: the worker lets it pass, removes the job's work folder (every
worker already does that in a `finally`) and leaves the job as the API stored it. Nothing is
written to the library, no error and no alert is recorded.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator

logger = logging.getLogger(__name__)


class JobCancelled(Exception):
    """The running job was cancelled by a person; not an error."""


class CancelToken:
    """A stop request for one running job. Safe to use from the API thread and the worker thread."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._killers: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        """Ask the job to stop: the next `check()` raises, and registered helpers are killed."""
        with self._lock:
            self._event.set()
            killers = list(self._killers)
        for kill in killers:
            self._run(kill)

    def check(self) -> None:
        """Raise `JobCancelled` if a stop was asked for. Called from the job's progress hooks."""
        if self._event.is_set():
            raise JobCancelled

    @contextlib.contextmanager
    def kills(self, kill: Callable[[], None]) -> Iterator[None]:
        """While the block runs, `cancel()` calls `kill` (once the token is cancelled already, at
        once: a helper that starts after the request must not run to the end)."""
        with self._lock:
            self._killers.append(kill)
            already = self._event.is_set()
        if already:
            self._run(kill)
        try:
            yield
        finally:
            with self._lock:
                self._killers.remove(kill)

    @staticmethod
    def _run(kill: Callable[[], None]) -> None:
        try:
            kill()
        except Exception:  # a helper that is already gone must not break the cancellation
            logger.debug("could not stop a helper program", exc_info=True)
