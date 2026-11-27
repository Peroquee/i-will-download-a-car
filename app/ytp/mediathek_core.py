"""What polling, subscribing and a "load all" run have in common for Mediathek subscriptions (#154).

* `MediathekClient`: pages of a programme through `SearchService.programme` (the source's token
  bucket, so one request per second holds for every caller), errors as `MediathekError`.
* `scan`: walk the listing page by page into one list.
* `Queuer`: turn one item into a `direct` job filed as a series episode: filters, duplicates, the
  address check against the adapter's host list (no new host), the season/episode number, the job
  with its followers as owners, the memory row. Used by the poller, by the subscribe route's
  baseline and by the back-catalogue manager's Mediathek runs (one code path).
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo

from . import accounts, jobs, mediathek_match, mediathek_subscriptions
from .db import Database
from .direct_jobs import JOB_TYPE as DIRECT_JOB_TYPE
from .direct_jobs import DirectJobMetadata
from .direct_jobs import job_external_id as direct_external_id
from .mediathek_match import Item
from .mediathek_subscriptions import MediathekSubscription
from .metadata import sanitize_name
from .search.adapters.mediathekview import (
    PAGE_SIZE,
    SPEC,
    ProgrammePage,
    extension_of,
    usable_address,
)
from .search.base import SourceError
from .search.service import NoSourceEnabled, SearchService, SourceUnavailable, UnknownSource

logger = logging.getLogger(__name__)

SOURCE = SPEC.name  # "mediathekview"
PAGE_SECONDS = 30.0  # one request's deadline (the bucket wait counts in it)
POLL_PAGES_SMALL = 20  # pages a poll may read when the programme is small (<= 1000 hits) ...
POLL_PAGES_BIG = 4  # ... and when it is big: the newest 200 hits only
BIG_PROGRAMME = 1000
PREVIEW_PAGES = 20  # the subscribe question reads at most this many pages (1000 hits)


class MediathekError(Exception):
    """A programme could not be read. `kind` is `source` (the API refused or answered nonsense),
    `unavailable` (the search source is switched off) or `network`; `message` is safe to show."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


class MediathekClient:
    """`SearchService.programme` with the errors turned into `MediathekError`."""

    def __init__(
        self,
        service: SearchService,
        *,
        clock: Callable[[], float] = time.monotonic,
        page_seconds: float = PAGE_SECONDS,
    ):
        self._service = service
        self._clock = clock
        self._seconds = page_seconds

    def page(self, topic: str, broadcaster: str, offset: int) -> ProgrammePage:
        try:
            return self._service.programme(
                SOURCE, topic, broadcaster, offset, self._clock() + self._seconds
            )
        except (NoSourceEnabled, SourceUnavailable, UnknownSource) as error:
            raise MediathekError(
                "unavailable", "MediathekView is switched off or unavailable"
            ) from error
        except SourceError as error:
            raise MediathekError(
                "source", str(error)[:300] or "MediathekView did not answer"
            ) from error

    def programme_of(self, item_id: str) -> tuple[str, str] | None:
        try:
            return self._service.programme_of(SOURCE, item_id)
        except UnknownSource:
            return None


@dataclass
class Scan:
    """What a walk through a listing found."""

    items: list[Item] = field(default_factory=list)  # usable items of the programme, newest first
    total: int | None = None  # the API's hit count (for the query, not only the programme)
    pages: int = 0
    complete: bool = False  # every hit up to `total` was read
    oldest: int | None = None  # the oldest broadcast time read


def scan(
    client: MediathekClient,
    topic: str,
    broadcaster: str,
    *,
    max_pages: int,
    stop: Callable[[ProgrammePage, Scan], bool] | None = None,
) -> Scan:
    """Read pages from the newest until the end of the listing, `max_pages`, or `stop(page, scan)`
    says so (it is asked after a page was added). Only items of the programme (exact topic,
    and the broadcaster if one is chosen) are kept."""
    found = Scan()
    offset = 0
    while found.pages < max_pages:
        page = client.page(topic, broadcaster, offset)
        found.pages += 1
        if found.total is None:
            found.total = page.total
        for item in page.items:
            if mediathek_match.belongs(item, topic, broadcaster):
                found.items.append(item)
            if item.published is not None:
                found.oldest = (
                    item.published if found.oldest is None else min(found.oldest, item.published)
                )
        offset += page.raw_count
        if page.raw_count == 0 or (found.total is not None and offset >= found.total):
            found.complete = True
            return found
        if page.raw_count < PAGE_SIZE and found.total is None:
            found.complete = True  # a short page without a count is the last one
            return found
        if stop is not None and stop(page, found):
            return found
    return found


# --------------------------------------------------------------------------- queueing


@dataclass(frozen=True)
class Outcome:
    """What `Queuer.queue` did with one item: `state` is the episode row's state; `created` is
    True when a new download job was made; `reason` names a filter or refusal."""

    state: str  # queued | skipped | gone
    reason: str = ""
    created: bool = False
    job_id: int | None = None


class Queuer:
    """Queue Mediathek items of subscriptions as direct downloads filed as series episodes."""

    def __init__(
        self,
        db: Database,
        zone: tzinfo,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.db = db
        self.zone = zone
        self._now = now

    def judge(self, sub: MediathekSubscription, item: Item) -> str | None:
        """The reason the subscription does not want the item (a filter, or a duplicate of an item
        it queued before), or None."""
        reason = mediathek_match.judge(item, sub.filters)
        if reason is not None:
            return reason
        if mediathek_match.is_duplicate(item, mediathek_subscriptions.known_items(self.db, sub.id)):
            return "duplicate"
        return None

    def queue(
        self,
        sub: MediathekSubscription,
        item: Item,
        *,
        followers: list[int],
        run_id: int | None = None,
        judged: bool = False,
    ) -> Outcome:
        """Judge the item (unless `judged`) and queue it. The memory row is written in every case,
        so the item is never looked at again by a poll."""
        if not judged:
            reason = self.judge(sub, item)
            if reason is not None:
                mediathek_subscriptions.record_episode(self.db, sub.id, item, "skipped", reason)
                return Outcome("skipped", reason)
        candidates = mediathek_match.pick_url(item, sub.quality)
        try:
            address = usable_address(candidates)
        except SourceError:
            reason = "host" if candidates else "no_url"
            mediathek_subscriptions.record_episode(self.db, sub.id, item, "skipped", reason)
            return Outcome("skipped", reason)
        for attempt in range(2):
            try:
                return self._create(sub, item, address, followers, run_id)
            except sqlite3.IntegrityError:
                # another writer took the same (season, episode) a moment ago: number again
                if attempt:
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    def _number(self, sub: MediathekSubscription, item: Item) -> tuple[int, int]:
        """The item's season and episode: the ones stored for it (a download that is queued again
        keeps its number), else a free one (see `mediathek_match.number_for`)."""
        rows = self.db.query(
            "SELECT season, episode FROM mediathek_episodes "
            "WHERE subscription_id = ? AND api_id = ? AND season IS NOT NULL",
            (sub.id, item.api_id),
        )
        if rows:
            return rows[0]["season"], rows[0]["episode"]
        taken = mediathek_subscriptions.taken_numbers(self.db, sub.id)
        return mediathek_match.number_for(item, taken, self.zone, self._now())

    def _create(
        self,
        sub: MediathekSubscription,
        item: Item,
        address: str,
        followers: list[int],
        run_id: int | None,
    ) -> Outcome:
        season, episode = self._number(sub, item)
        day = mediathek_match.aired_on(item, self.zone, self._now())
        metadata = DirectJobMetadata(
            source=SOURCE,
            item_id=item.api_id,
            url=address,
            title=sub.title,
            target="series",
            extension_hint=extension_of(address),
            size_bytes=item.size_bytes,
            season=season,
            episode=episode,
            episode_title=sanitize_name(item.title, "episode"),
            aired=day.isoformat(),
            plot=mediathek_match.xml_text(item.description, mediathek_match.MAX_PLOT) or None,
            backcatalog=run_id is not None,
        )
        job, outcome = jobs.submit_job(
            self.db,
            DIRECT_JOB_TYPE,
            direct_external_id(SOURCE, item.api_id),
            metadata.to_json(),
            retry_failed=False,
            backcatalog_run_id=run_id,
        )
        created = outcome == "created"
        if created:
            for follower in followers:
                accounts.add_job_owner(self.db, job.id, follower)
        # A job that already existed (the item was downloaded by hand from the search, or an
        # earlier poll crashed after queueing) is known now; it keeps its own numbers.
        mediathek_subscriptions.record_episode(
            self.db,
            sub.id,
            item,
            "queued",
            season=season if created else None,
            episode=episode if created else None,
            job_id=job.id,
        )
        logger.info(
            "mediathek episode queued" if created else "mediathek episode already known",
            extra={"subscription_id": sub.id, "job_id": job.id},
        )
        return Outcome("queued", created=created, job_id=job.id)


class MediathekRuns:
    """The Mediathek side of the back-catalogue manager's runs (#154): what is kind-specific
    (reading the stored item, queueing it as a series episode, noting a depublished one). The
    pacing, pausing, settling and cancelling are `BackcatalogManager`'s, for both kinds."""

    def __init__(self, db: Database, queuer: Queuer, worker):
        self.db = db
        self._queuer = queuer
        self._worker = worker

    def get(self, subscription_id: int) -> MediathekSubscription | None:
        return mediathek_subscriptions.get(self.db, subscription_id)

    @staticmethod
    def item(payload: str | None) -> Item | None:
        return Item.from_payload(payload)

    def queue(
        self, sub: MediathekSubscription, item: Item, followers: list[int], run_id: int
    ) -> Outcome:
        """The filters were applied when the run was listed: the item is queued as it is."""
        return self._queuer.queue(sub, item, followers=followers, run_id=run_id, judged=True)

    def mark_gone(self, subscription_id: int, api_id: str) -> None:
        mediathek_subscriptions.mark_gone(self.db, subscription_id, api_id)

    def wake(self) -> None:
        if self._worker is not None:
            self._worker.wake()
