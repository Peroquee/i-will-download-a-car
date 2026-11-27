"""Polling Mediathek subscriptions (issue #154).

`MediathekPoller` is the channel and podcast poller (`SubscriptionPoller`: which subscriptions are
due, one at a time, spread out, a retry after an error, "check now") with a Mediathek look in
place of a feed fetch. A look asks the API for the programme's newest items through
`SearchService.programme`, i.e. through the source's token bucket: the source's one request per
second holds for every subscription together.

**A look costs one request in the common case.** Page 1 (the 50 newest hits) says how many hits the
whole query has. If nothing on it is new and that count is the one stored at the last complete look,
the programme did not change and the look ends. Otherwise (something new, or a changed count: an
item can appear with an old broadcast time, deep in the list) the poll reads on, at most
`POLL_PAGES_SMALL` pages (1000 hits), or `POLL_PAGES_BIG` for a programme with more than 1000 hits
(only the newest 200 are looked at).

**What is known is never downloaded again.** Every item the subscription has seen has a row in
`mediathek_episodes` (queued, skipped, gone); the baseline written when subscribing (everything
that was there) makes "only new" exact. A job in any state also counts (`submit_job` with
`retry_failed=False`): a file the owner deleted is not downloaded again (#138), a failed one is not
retried by the poll.

**Expiry.** A download whose file is gone (HTTP 404/410: `failure_kind = 'gone'`) is never retried;
`reconcile` marks its row `gone` and the subscription shows "N no longer available".
"""

from __future__ import annotations

import logging

from . import accounts, mediathek_match, mediathek_subscriptions
from .mediathek_core import (
    BIG_PROGRAMME,
    POLL_PAGES_BIG,
    POLL_PAGES_SMALL,
    MediathekClient,
    MediathekError,
    Queuer,
)
from .mediathek_subscriptions import MediathekSubscription
from .poll_schedule import Schedule
from .subscription_poller import SubscriptionPoller

logger = logging.getLogger(__name__)

POLL_JOB_ID = "mediathek-poll"


class MediathekPoller(SubscriptionPoller):
    """See the module text. `worker` is the direct-download worker (woken after a queue)."""

    feed_errors = (MediathekError,)
    kind = "mediathek"

    def __init__(self, db, client: MediathekClient, worker, queuer: Queuer, **kw):
        super().__init__(db, client, worker, **kw)  # type: ignore[arg-type]
        self.client = client
        self.queuer = queuer

    # -- what differs from the channel poller ----------------------------------------------------

    def _all(self) -> list[MediathekSubscription]:  # type: ignore[override]
        return mediathek_subscriptions.list_all(self.db)

    def _key(self, sub: MediathekSubscription) -> str:  # type: ignore[override]
        return f"mediathek:{sub.id}"

    def default_schedule(self) -> Schedule:
        """The environment's interval (`MEDIATHEK_POLL_MINUTES`); there is no admin default row
        and no smart mode: a Mediathek has no learned publishing times."""
        return Schedule(self.poll_minutes, None, "fixed")

    def _fill_history(self, sub) -> None:  # type: ignore[no-untyped-def,override]
        """Nothing to fill: a Mediathek item has its broadcast time on every look."""

    def _refresh_logo(self, sub, image_url=None) -> None:  # type: ignore[no-untyped-def,override]
        """A Mediathek programme has no logo."""

    def _record(self, sub: MediathekSubscription, error: str | None) -> None:  # type: ignore[override]
        mediathek_subscriptions.record_poll(self.db, sub.id, error, self._now())

    # -- one look ----------------------------------------------------------------------------------

    def poll(self, sub: MediathekSubscription) -> int:  # type: ignore[override]
        """Look at one programme now. Returns how many downloads were queued (MediathekError)."""
        try:
            fresh, total, finished = self._look(sub)
        except MediathekError as error:
            self._record(sub, error.message)
            raise
        queued = self._queue(sub, fresh)
        mediathek_subscriptions.reconcile(self.db, sub.id)
        mediathek_subscriptions.record_poll(
            self.db, sub.id, None, self._now(), total=total if finished else None
        )
        logger.info(
            "mediathek programme polled",
            extra={"subscription_id": sub.id, "new": len(fresh), "queued": queued},
        )
        return queued

    def _look(
        self, sub: MediathekSubscription
    ) -> tuple[list[mediathek_match.Item], int | None, bool]:
        """The new items (oldest first), the API's hit count, and whether the look was complete
        enough to remember that count."""
        known = mediathek_subscriptions.known_ids(self.db, sub.id)
        floor = sub.floor_ts

        def is_new(item: mediathek_match.Item) -> bool:
            if item.api_id in known:
                return False
            return not (floor is not None and item.published is not None and item.published < floor)

        found: list[mediathek_match.Item] = []
        offset = 0
        pages = 0
        total: int | None = None
        finished = False
        while True:
            page = self.client.page(sub.topic, sub.broadcaster, offset)
            pages += 1
            if total is None:
                total = page.total
            found += [
                item
                for item in page.items
                if mediathek_match.belongs(item, sub.topic, sub.broadcaster)
            ]
            offset += page.raw_count
            if page.raw_count == 0 or (total is not None and offset >= total):
                finished = True
                break
            if (
                pages == 1
                and not any(map(is_new, found))
                and sub.last_total is not None
                and total == sub.last_total
            ):
                finished = True  # nothing changed since the last complete look
                break
            cap = POLL_PAGES_BIG if (total or 0) > BIG_PROGRAMME else POLL_PAGES_SMALL
            if pages >= cap:
                finished = (
                    total or 0
                ) > BIG_PROGRAMME  # a big programme is only ever read at its top
                break
        fresh = [item for item in found if is_new(item)]
        fresh.sort(key=lambda item: (item.published or 0, item.api_id))
        return fresh, total, finished

    def _queue(self, sub: MediathekSubscription, fresh: list[mediathek_match.Item]) -> int:
        followers = accounts.followers(self.db, "mediathek", sub.id)
        queued = 0
        for item in fresh:
            outcome = self.queuer.queue(sub, item, followers=followers)
            queued += outcome.created
        return queued
